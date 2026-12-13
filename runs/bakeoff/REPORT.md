# Inkling 2 Mini bake-off

**Stopped at architecture validation. Keep Gemma pending a measured comparison.**

I downloaded the first 4,096 bytes of Unsloth’s `Inkling-2-Mini-UD-Q4_K_M.gguf` (16,610,544,608 bytes) and read its GGUF v3 metadata. It declares `general.architecture = inkling2_loop`. I copied that key and value into a zero-tensor GGUF to check architecture recognition before downloading the weights. [Publisher GGUF](https://huggingface.co/unsloth/Inkling-2-Mini-GGUF/blob/main/Inkling-2-Mini-UD-Q4_K_M.gguf)

Gemma’s installed `llama-server` from build `b12336` exited with code 1 on the CPU-only probe. The loader reported:

```text
llama_model_load: error loading model: unknown model architecture: 'inkling2_loop'
```

The probe used zero GPU layers and disabled warmup. It completed while the GPU queue was still active. Gemma’s process was left running throughout, so restoration and its post-restore health checks were unnecessary. The publisher identifies looped-layer support as a requirement. [Unsloth runtime guide](https://unsloth.ai/docs/models/inkling-2-mini#run-inkling-2-mini-guide)

## Runtime needed for a future bake-off

Use a llama.cpp release that implements the GGUF architecture `inkling2_loop`, or another engine that supports Inkling 2 Mini’s looped layers and the chosen weight format. Mainline llama.cpp added the architecture in #32694. The installed `b12336` build is the blocker for this run. [Mainline architecture support](https://github.com/ggml-org/llama.cpp/pull/32694)

| Frozen benchmark | Cases | Gemma baseline | Inkling |
| --- | ---: | ---: | --- |
| Receipt totals | 125 | 98.4% | Unrun |
| Ticket triage | 76 | 93.4% | Unrun |
| Review labels | 49 | 93.9% | Unrun |
| Command validity holdout | 117 | 94.9% | Unrun |
| TAT-QA dev | 150 | 81.3% exact match | Unrun |

The loader failure triggered the stop rule. No assay envelopes or TAT-QA rows were produced, so the completed-run verifier cannot recompute scores. Misses by family, refusals, tokens, and speed remain unmeasured.
