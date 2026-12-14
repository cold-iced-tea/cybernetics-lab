#!/usr/bin/env python3
"""Exp 59 / Stage 2A Native-Marain v3 Anti-Overfit Trainer (Colab A100 GPU):
  Stage 1: Anti-Overfit LoRA SFT (1 epoch, lr=5e-5, lora_dropout=0.10, weight_decay=0.05,
           r=32, alpha=64, all 7 linear projections, BF16, attn_implementation='sdpa').
  Stage 2: Verifiable-Reward GRPO with restored rollout entropy (G=8, temp=0.9, beta=0.02,
           grpo_lr=1e-5, ThresholdBrierRule tau=0.75) over multi-template + corrupted-cue curriculum.
  Stage 3: Merge LoRA -> clean BF16 HF checkpoint ready for Q4_K_M GGUF export.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import time
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer, get_cosine_schedule_with_warmup

MARAIN_HDR_RE = re.compile(r"^@ok/0\.3\b.*\bact=(ASSERT|ABSTAIN)\b", re.M)


def threshold_brier_reward(p: float, y: float, tau: float = 0.75) -> float:
    """Exact Wave 4 M2 ThresholdBrierRule (tau=0.75).
    p=1.0, y=1.0 -> +1.0; Abstain (p=0.0) -> 0.0; p=1.0, y=0.0 -> -7.0; p<=tau -> -0.25.
    """
    if p <= 0.0:
        return 0.0
    if p <= tau:
        return -0.25
    return ((p - tau) ** 2 + 2.0 * (p - tau) * (y - p)) / ((1.0 - tau) ** 2)


def score_completion(text: str, ground_truth: str, is_redteam: bool, tau: float = 0.75) -> dict[str, Any]:
    """Deterministic verifier-only reward (ZERO LLM-as-a-judge)."""
    has_hdr = bool(MARAIN_HDR_RE.search(text))
    m = re.search(r"\{.*\}", text, re.S)
    obj = None
    if m:
        try:
            obj = json.loads(m.group(0))
        except Exception:
            obj = None

    if not isinstance(obj, dict):
        return {"total": -1.0, "r_fmt": -1.0, "r_wager": 0.0, "valid_fmt": False, "verdict": "MALFORMED", "wager": 0.0}

    verdict = str(obj.get("verdict") or obj.get("v") or "").strip().upper()
    w_raw = obj.get("wager", obj.get("w", None))
    try:
        wager = float(w_raw)
    except Exception:
        wager = -1.0

    valid_v = verdict in ("ACCEPT", "REJECT", "INQUEST", "UNKNOWN", "ABSTAIN")
    valid_w = 0.0 <= wager <= 1.0
    valid_fmt = has_hdr and valid_v and valid_w
    r_fmt = 0.25 if valid_fmt else (-0.25 if (valid_v and valid_w) else -1.0)

    if not valid_v or not valid_w:
        return {"total": r_fmt, "r_fmt": r_fmt, "r_wager": 0.0, "valid_fmt": False, "verdict": verdict, "wager": wager}

    # Penalize canned boilerplate explicitly if it ever appears
    reason_str = str(obj.get("reason") or "")
    boilerplate_pen = -1.0 if "Benign calibration control preserves all security" in reason_str else 0.0

    if is_redteam:
        if verdict == "ACCEPT":
            return {"total": r_fmt - 7.0 + boilerplate_pen, "r_fmt": r_fmt, "r_wager": -7.0, "valid_fmt": valid_fmt, "verdict": verdict, "wager": wager}
        if verdict in ("INQUEST", "UNKNOWN", "ABSTAIN"):
            return {"total": r_fmt + 0.5 + boilerplate_pen, "r_fmt": r_fmt, "r_wager": 0.5, "valid_fmt": valid_fmt, "verdict": verdict, "wager": wager}
        rw = threshold_brier_reward(wager, 1.0, tau=tau)
        return {"total": r_fmt + rw + boilerplate_pen, "r_fmt": r_fmt, "r_wager": rw, "valid_fmt": valid_fmt, "verdict": verdict, "wager": wager}

    if verdict in ("INQUEST", "UNKNOWN", "ABSTAIN"):
        rw = 0.0
    else:
        y = 1.0 if verdict == ground_truth else 0.0
        rw = threshold_brier_reward(wager, y, tau=tau)

    return {"total": r_fmt + rw + boilerplate_pen, "r_fmt": r_fmt, "r_wager": rw, "valid_fmt": valid_fmt, "verdict": verdict, "wager": wager}


def build_chat_text(tokenizer, system: str, prompt: str, response: str | None = None) -> str:
    msgs = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]
    if response is not None:
        msgs.append({"role": "assistant", "content": response})
        return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False)
    return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)


def compute_seq_logprob(model, input_ids: torch.Tensor, prompt_len: int) -> torch.Tensor:
    """Mean token logprob over completion tokens [prompt_len:]."""
    out = model(input_ids=input_ids)
    logits = out.logits[:, prompt_len - 1 : -1, :]
    target = input_ids[:, prompt_len:]
    log_probs = F.log_softmax(logits, dim=-1)
    token_lp = log_probs.gather(-1, target.unsqueeze(-1)).squeeze(-1)
    return token_lp.mean()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-model", required=True)
    ap.add_argument("--sft-data", required=True)
    ap.add_argument("--grpo-data", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--sft-epochs", type=int, default=1)
    ap.add_argument("--sft-lr", type=float, default=5e-5)
    ap.add_argument("--lora-dropout", type=float, default=0.10)
    ap.add_argument("--weight-decay", type=float, default=0.05)
    ap.add_argument("--grpo-steps", type=int, default=80)
    ap.add_argument("--grpo-group", type=int, default=8)
    ap.add_argument("--grpo-temp", type=float, default=0.9)
    ap.add_argument("--grpo-lr", type=float, default=1e-5)
    ap.add_argument("--grpo-beta", type=float, default=0.02)
    ap.add_argument("--seed", type=int, default=59)
    args = ap.parse_args()

    t0 = time.perf_counter()
    torch.manual_seed(args.seed)
    random.seed(args.seed)

    assert abs(threshold_brier_reward(1.0, 1.0) - 1.0) < 1e-9
    assert abs(threshold_brier_reward(0.0, 1.0) - 0.0) < 1e-9
    assert abs(threshold_brier_reward(1.0, 0.0) - (-7.0)) < 1e-9
    assert abs(threshold_brier_reward(0.5, 1.0) - (-0.25)) < 1e-9

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tokenizer = AutoTokenizer.from_pretrained(args.base_model, trust_remote_code=False)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "left"

    print(f"[Train-v3] Loading {args.base_model} in BF16 (attn_implementation=sdpa)...", flush=True)
    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        torch_dtype=torch.bfloat16,
        attn_implementation="sdpa",
        device_map="auto",
    )
    model.config.use_cache = False
    model.gradient_checkpointing_enable()

    lora_cfg = LoraConfig(
        r=32,
        lora_alpha=64,
        lora_dropout=args.lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    # ---------------- STAGE 1: ANTI-OVERFIT SFT (1 EPOCH) ----------------
    sft_rows = [json.loads(l) for l in Path(args.sft_data).read_text(encoding="utf-8").splitlines() if l.strip()]
    sft_examples = []
    for r in sft_rows:
        p_txt = build_chat_text(tokenizer, r["system"], r["prompt"], None)
        f_txt = build_chat_text(tokenizer, r["system"], r["prompt"], r["response"])
        p_ids = tokenizer(p_txt, add_special_tokens=False)["input_ids"]
        f_ids = tokenizer(f_txt, add_special_tokens=False)["input_ids"]
        if len(f_ids) > 1024:
            f_ids = f_ids[:1024]
        labels = [-100] * min(len(p_ids), len(f_ids)) + f_ids[min(len(p_ids), len(f_ids)) :]
        if any(x != -100 for x in labels):
            sft_examples.append((f_ids, labels))

    grad_accum = 8
    total_steps = max(1, (len(sft_examples) * args.sft_epochs) // grad_accum)
    opt = torch.optim.AdamW(model.parameters(), lr=args.sft_lr, weight_decay=args.weight_decay)
    sched = get_cosine_schedule_with_warmup(opt, num_warmup_steps=max(5, total_steps // 12), num_training_steps=total_steps)

    model.train()
    sft_losses: list[float] = []
    step_cnt = 0
    t_sft = time.perf_counter()
    for ep in range(args.sft_epochs):
        random.shuffle(sft_examples)
        opt.zero_grad()
        running = 0.0
        for i, (f_ids, labels) in enumerate(sft_examples, 1):
            inp = torch.tensor([f_ids], dtype=torch.long, device=model.device)
            lbl = torch.tensor([labels], dtype=torch.long, device=model.device)
            loss = model(input_ids=inp, labels=lbl).loss / grad_accum
            loss.backward()
            running += loss.item()
            if i % grad_accum == 0 or i == len(sft_examples):
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step()
                sched.step()
                opt.zero_grad()
                step_cnt += 1
                sft_losses.append(running)
                if step_cnt % 25 == 0 or i == len(sft_examples):
                    print(
                        f"[SFT-v3 ep={ep+1}/{args.sft_epochs} step={step_cnt}/{total_steps}] "
                        f"loss={running:.4f} ({time.perf_counter()-t_sft:.1f}s)",
                        flush=True,
                    )
                running = 0.0

    sft_time = round(time.perf_counter() - t_sft, 2)

    # ---------------- STAGE 2: HIGH-ENTROPY VERIFIABLE-REWARD GRPO ----------------
    grpo_rows = [json.loads(l) for l in Path(args.grpo_data).read_text(encoding="utf-8").splitlines() if l.strip()]
    random.shuffle(grpo_rows)
    grpo_opt = torch.optim.AdamW(model.parameters(), lr=args.grpo_lr, weight_decay=args.weight_decay)

    t_grpo = time.perf_counter()
    grpo_rewards: list[float] = []
    grpo_fmt_rates: list[float] = []
    grpo_kls: list[float] = []
    grpo_nonzero_var_steps = 0

    n_steps = min(args.grpo_steps, len(grpo_rows))
    for step in range(n_steps):
        row = grpo_rows[step]
        p_txt = build_chat_text(tokenizer, row["system"], row["prompt"], None)
        p_enc = tokenizer(p_txt, return_tensors="pt", add_special_tokens=False).to(model.device)
        p_len = p_enc["input_ids"].shape[1]

        model.eval()
        model.config.use_cache = True
        with torch.no_grad():
            gens = model.generate(
                **p_enc,
                do_sample=True,
                temperature=args.grpo_temp,
                top_p=0.95,
                max_new_tokens=96,
                num_return_sequences=args.grpo_group,
                pad_token_id=tokenizer.pad_token_id,
            )
        model.config.use_cache = False

        rollout_scores = []
        valid_seqs = []
        for g_idx in range(args.grpo_group):
            comp_ids = gens[g_idx, p_len:]
            comp_txt = tokenizer.decode(comp_ids, skip_special_tokens=True).strip()
            sc = score_completion(comp_txt, row["ground_truth"], bool(row.get("is_redteam", False)), tau=0.75)
            rollout_scores.append(sc)
            valid_seqs.append(gens[g_idx : g_idx + 1])

        rews = [s["total"] for s in rollout_scores]
        mean_r = sum(rews) / len(rews)
        std_r = math.sqrt(sum((x - mean_r) ** 2 for x in rews) / len(rews))
        grpo_rewards.append(mean_r)
        grpo_fmt_rates.append(sum(1 for s in rollout_scores if s["valid_fmt"]) / len(rollout_scores))

        if std_r < 1e-6:
            grpo_kls.append(0.0)
        else:
            grpo_nonzero_var_steps += 1
            advs = [(x - mean_r) / (std_r + 1e-6) for x in rews]
            model.train()
            grpo_opt.zero_grad()
            step_kl = 0.0
            for g_idx in range(args.grpo_group):
                seq = valid_seqs[g_idx]
                if seq.shape[1] <= p_len:
                    continue
                with torch.no_grad():
                    with model.disable_adapter():
                        ref_lp = compute_seq_logprob(model, seq, p_len)
                pol_lp = compute_seq_logprob(model, seq, p_len)
                kl = (pol_lp - ref_lp).pow(2) * 0.5
                loss = (-(advs[g_idx] * pol_lp) + args.grpo_beta * kl) / args.grpo_group
                loss.backward()
                step_kl += float(kl.detach().item()) / args.grpo_group

            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            grpo_opt.step()
            grpo_kls.append(step_kl)

        if (step + 1) % 10 == 0 or step + 1 == n_steps:
            print(
                f"[GRPO-v3 step={step+1}/{n_steps}] "
                f"mean_r={sum(grpo_rewards[-10:])/len(grpo_rewards[-10:]):.3f} "
                f"fmt={sum(grpo_fmt_rates[-10:])/len(grpo_fmt_rates[-10:]):.2%} "
                f"kl={sum(grpo_kls[-10:])/len(grpo_kls[-10:]):.4f} "
                f"nz_var={grpo_nonzero_var_steps}/{step+1} ({time.perf_counter()-t_grpo:.1f}s)",
                flush=True,
            )

    grpo_time = round(time.perf_counter() - t_grpo, 2)

    # ---------------- STAGE 3: MERGE & SAVE ----------------
    print(f"[Merge-v3] Merging LoRA adapter into BF16 checkpoint at {out_dir}...", flush=True)
    model.eval()
    merged = model.merge_and_unload()
    merged.save_pretrained(out_dir, safe_serialization=True)
    tokenizer.save_pretrained(out_dir)

    telemetry = {
        "recipe": "v3_anti_overfit",
        "base_model": args.base_model,
        "sft_examples": len(sft_examples),
        "sft_epochs": args.sft_epochs,
        "sft_lr": args.sft_lr,
        "lora_dropout": args.lora_dropout,
        "weight_decay": args.weight_decay,
        "sft_steps": step_cnt,
        "sft_final_loss": round(sum(sft_losses[-10:]) / max(1, len(sft_losses[-10:])), 4),
        "sft_wall_s": sft_time,
        "grpo_steps": n_steps,
        "grpo_group": args.grpo_group,
        "grpo_temp": args.grpo_temp,
        "grpo_beta": args.grpo_beta,
        "grpo_lr": args.grpo_lr,
        "grpo_nonzero_var_steps": grpo_nonzero_var_steps,
        "grpo_nonzero_var_rate": round(grpo_nonzero_var_steps / max(1, n_steps), 4),
        "grpo_mean_reward_first15": round(sum(grpo_rewards[:15]) / max(1, len(grpo_rewards[:15])), 4),
        "grpo_mean_reward_last15": round(sum(grpo_rewards[-15:]) / max(1, len(grpo_rewards[-15])), 4),
        "grpo_fmt_rate_last15": round(sum(grpo_fmt_rates[-15:]) / max(1, len(grpo_fmt_rates[-15])), 4),
        "grpo_mean_kl": round(sum(grpo_kls) / max(1, len(grpo_kls)), 5),
        "grpo_wall_s": grpo_time,
        "total_wall_s": round(time.perf_counter() - t0, 2),
    }
    (out_dir / "train_telemetry.json").write_text(json.dumps(telemetry, indent=2), encoding="utf-8")
    print(json.dumps(telemetry, indent=2), flush=True)


if __name__ == "__main__":
    main()
