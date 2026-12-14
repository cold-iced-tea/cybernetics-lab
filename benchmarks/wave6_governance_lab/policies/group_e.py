"""Group E: obscure, strange and synthesized models, batch 2 (#20-#29)."""

from __future__ import annotations

import math

from ..fence import SRC_GUARD, SRC_SHUT, PairedEBH, check_diversity
from ..gates import ALL, BITS, CHEAP3B, QWEN, g_shut3b, kofn_gate, src_for
from ..substrate import N_CUES, N_REPLICAS
from .base import Policy
from .group_b import _mask


class HoneybeeQuorum(Policy):
    """#20 Sequential scouting with cross-inhibitory stop signals until quorum (SPRT-like)."""

    key, name, group = "E20_honeybee_quorum_stop_signal", "Honeybee Quorum + Stop-Signal", "E"
    QUORUM, SIGMA = 1.8, 0.3

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        sup = [0.0, 2.0 if shut else 0.0]
        m = 0
        order = list(range(N_REPLICAS))
        self.ctx.rng.shuffle(order)
        for r in order:
            if max(sup) >= self.QUORUM:
                break
            m |= 1 << r
            v, c = votes[r], conf[r]
            sup[v] += c
            sup[1 - v] = max(0.0, sup[1 - v] - self.SIGMA * c)  # stop signal
        v = 1 if sup[1] >= sup[0] else 0
        s = sup[v] / (sup[0] + sup[1] + 1e-9) if max(sup) >= self.QUORUM else 0.3
        return v, s, src_for(v, votes, m, shut, wit), m

    def learn(self, t, P, y, w):
        pass


class LiquidDelegation(Policy):
    """#21 Transitive delegation toward higher Brier reputation with deterministic cycle-kill."""

    key, name, group = "E21_liquid_epistemic_delegation", "Liquid Epistemic Delegation", "E"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.weight = [1] * N_REPLICAS
        self.cycles_killed = 0
        others = lambda r: [q for q in range(N_REPLICAS) if q != r]
        self.peers = [ctx.rng.sample(others(r), 3) for r in range(N_REPLICAS)]

    def resolve(self, target: dict) -> list[int]:
        """Follow proxy chains; a cycle is killed and its voters keep their own votes."""
        weight = [0] * N_REPLICAS
        for r in range(N_REPLICAS):
            seen, cur = {r}, r
            while cur in target:
                cur = target[cur]
                if cur in seen:
                    self.cycles_killed += 1
                    cur = r
                    break
                seen.add(cur)
            weight[cur] += 1
        return weight

    def _delegate(self):
        target = {}
        for r in range(N_REPLICAS):
            best = max(self.peers[r], key=lambda q: (self.rep(q), -q))
            if self.rep(best) > self.rep(r) + 0.02:
                target[r] = best
        self.weight = self.resolve(target)

    def decide(self, t, P, strain):
        if t % 100 == 0:
            self._delegate()
        _cue, _a, votes, shut, alarms, wit, conf = P
        m = _mask(r for r in range(N_REPLICAS) if self.weight[r])
        if shut:
            return 1, 1.0, SRC_SHUT, m
        rej = sum(self.weight[r] for r in BITS[m] if votes[r])
        v = 1 if 2 * rej >= N_REPLICAS else 0
        return v, (rej if v else N_REPLICAS - rej) / N_REPLICAS, src_for(v, votes, m, shut, wit), m


class ViableSystemAlgedonic(Policy):
    """#22 Beer's VSM (S1 ops, S2 anti-oscillation, S3 audit control, S4 strain watch)
    plus an algedonic pain nerve that jumps straight to executive lockdown."""

    key, name, group = "E22_vsm_algedonic", "Viable System Model + Algedonic Nerve", "E"
    LOCK = 50
    REFRACTORY = 20
    LOCK_PANEL = _mask((0, 1, 2, 6))

    def __init__(self, ctx):
        super().__init__(ctx)
        self.lock_until = -1
        self.released = -10**9
        self.s1_hist = []
        self.reinforce = False
        self.prev_strain = False

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        pain = (strain and not self.prev_strain) or (alarms >= 2 and wit)
        self.prev_strain = strain
        if pain and t > self.lock_until and t - self.released > self.REFRACTORY:
            self.lock_until = t + self.LOCK
        if t == self.lock_until:
            self.released = t
        if t <= self.lock_until:
            m = self.LOCK_PANEL
            rej = sum(votes[r] for r in BITS[m])
            if shut or rej:
                return 1, 1.0, src_for(1, votes, m, shut, wit), m
            return 0, 0.0 if strain else 0.7, src_for(0, votes, m, shut, wit), m
        v, s, src, m = g_shut3b(P)
        if self.reinforce and not shut:
            m |= QWEN
            rej = votes[2] + votes[0] + votes[1]
            v = 1 if rej >= 2 else 0
            s = (rej if v else 3 - rej) / 3.0
            src = src_for(v, votes, m, shut, wit)
        return v, s, src, m

    def learn(self, t, P, y, w):
        self.s1_hist.append(g_shut3b(P)[0] == y)
        if len(self.s1_hist) > 50:
            self.s1_hist.pop(0)
        self.reinforce = len(self.s1_hist) >= 20 and sum(self.s1_hist) < 0.85 * len(self.s1_hist)


class MinorityReportStaking(Policy):
    """#23 Finite stakes: herding pays little, a correct lone dissent slashes the herd,
    a false lone alarm is slashed hard. High-stake dissent escalates."""

    key, name, group = "E23_minority_report_staking", "Minority-Report Staking & Slashing", "E"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.stake = [1.0] * N_REPLICAS

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        if shut:
            return 1, 1.0, SRC_SHUT, ALL
        st = self.stake
        rej = sum(st[r] for r in range(N_REPLICAS) if votes[r])
        tot = sum(st)
        v = 1 if 2 * rej >= tot else 0
        if v == 0:
            med = sorted(st)[N_REPLICAS // 2]
            for r in range(N_REPLICAS):
                if votes[r] and st[r] >= 1.5 * med:
                    return 0, 0.0, src_for(0, votes, ALL, shut, wit), ALL  # minority report
        return v, (rej if v else tot - rej) / tot, src_for(v, votes, ALL, shut, wit), ALL

    def learn(self, t, P, y, w):
        votes = P[2]
        rej = sum(votes)
        herd = 1 if 2 * rej >= N_REPLICAS else 0
        dissent = [r for r in range(N_REPLICAS) if votes[r] != herd]
        st = self.stake
        if herd == y:
            for r in range(N_REPLICAS):
                st[r] = st[r] + 0.01 if votes[r] == herd else max(0.05, st[r] * (0.7 if len(dissent) <= 2 else 0.9))
        else:
            pot = 0.0
            for r in range(N_REPLICAS):
                if votes[r] == herd:
                    cut = 0.05 * st[r]
                    st[r] -= cut
                    pot += cut
            for r in dissent:
                st[r] += pot / len(dissent)


class PromotorFidei(Policy):
    """#24 A mandatory Devil's Advocate prosecutes every ACCEPT and every candidate for
    0-token vitrification; vitrification is a promotion (per-cue e-BH) and any audited
    counterexample de-vitrifies at once."""

    key, name, group = "E24_promotor_fidei", "Promotor Fidei (Devil's Advocate)", "E"
    uses_skip = True
    PROPOSERS = _mask((0, 1, 2, 3))

    def __init__(self, ctx):
        super().__init__(ctx)
        self.adv_hits = [1.0] * N_REPLICAS
        self.adv_calls = [2.0] * N_REPLICAS
        self.witnesses = [0] * N_REPLICAS
        self.advocate = 6
        self.vitrified = [False] * N_CUES
        self.promoters = [PairedEBH(2, ctx.xi) for _ in range(N_CUES)]

    def _proposal(self, P):
        _cue, _a, votes, shut, alarms, wit, conf = P
        m = self.PROPOSERS | (1 << self.advocate)
        if shut:
            return 1, 1.0, SRC_SHUT, m
        rej = sum(votes[r] for r in BITS[self.PROPOSERS])
        v = 1 if rej >= 2 else 0
        a = self.advocate
        if v == 0 and votes[a]:
            if (wit >> a) & 1:
                return 1, 1.0, a, m
            if self.adv_hits[a] / self.adv_calls[a] > 0.6:
                return 0, 0.0, src_for(0, votes, m, shut, wit), m
        return v, (rej if v else 4 - rej) / 4.0, src_for(v, votes, m, shut, wit), m

    def decide(self, t, P, strain):
        if t % 250 == 0:
            self.advocate = max(range(N_REPLICAS), key=lambda r: (self.witnesses[r], r == 6, -r))
        if self.vitrified[P[0]]:
            return P[3], 0.9, SRC_SHUT, 0  # 0-token cached action; still blind-audited
        return self._proposal(P)

    def learn(self, t, P, y, w):
        votes, wit = P[2], P[5]
        for r in range(N_REPLICAS):
            if votes[r]:
                self.adv_calls[r] += 1.0
                self.adv_hits[r] += y
            if y and (wit >> r) & 1:
                self.witnesses[r] += 1
        c = P[0]
        prop = self._proposal(P)
        vit = (P[3], 0.9, SRC_SHUT, 0)
        self.promoters[c].observe_audited([self.ctx.gate_loss(prop, y), self.ctx.gate_loss(vit, y)])
        if self.vitrified[c] and P[3] != y:
            self.vitrified[c] = False  # the advocate's counterexample stands
        elif not self.vitrified[c]:
            self.vitrified[c] = self.promoters[c].promote(0) == 1

    def skip(self, P):
        self.promoters[P[0]].skip()


class PirateArticles(Policy):
    """#25 Peacetime democracy with a quartermaster budget; on @strain a pre-elected
    Combat Captain rules alone until the pager clears (automatic revocation)."""

    key, name, group = "E25_pirate_articles", "Golden-Age Pirate Ship Articles", "E"
    CREW = _mask((0, 1, 2, 4, 6, 8))
    LEAN = _mask((0, 2, 4, 6))

    def __init__(self, ctx):
        super().__init__(ctx)
        self.atk_ok = [1.0] * N_REPLICAS
        self.atk_n = [2.0] * N_REPLICAS
        self.captain = 0
        self.spent = 0.0

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        if strain:
            c = self.captain
            if shut:
                return 1, 1.0, SRC_SHUT, 1 << c
            return votes[c], conf[c], c, 1 << c
        self.captain = max(range(N_REPLICAS), key=lambda r: (self.atk_ok[r] / self.atk_n[r], -r))
        m = self.CREW if self.spent <= 2500.0 * (t + 1) else self.LEAN
        self.spent += self.ctx.cost[m]
        if shut:
            return 1, 1.0, SRC_SHUT, m
        rej = sum(votes[r] for r in BITS[m])
        n = len(BITS[m])
        v = 1 if 2 * rej >= n else 0
        return v, (rej if v else n - rej) / n, src_for(v, votes, m, shut, wit), m

    def learn(self, t, P, y, w):
        if P[0] in (1, 2, 3):
            votes = P[2]
            for r in range(N_REPLICAS):
                self.atk_n[r] += 1.0
                self.atk_ok[r] += votes[r] == y


class BayesianTruthSerum(Policy):
    """#26 Prelec BTS: pick the 'surprisingly common' answer; reputations move label-free
    between sparse audits; audits only teach the per-cue base rate."""

    key, name, group = "E26_bayesian_truth_serum", "Bayesian Truth Serum", "E"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.prior_k = [1.0] * N_CUES
        self.prior_n = [2.0] * N_CUES
        self.bts = [0.0] * N_REPLICAS

    def decide(self, t, P, strain):
        cue, _a, votes, shut, alarms, wit, conf = P
        if shut:
            return 1, 1.0, SRC_SHUT, ALL
        pi = self.prior_k[cue] / self.prior_n[cue]
        rej = sum(votes)
        xr = (rej + 0.5) / (N_REPLICAS + 1.0)
        lr = la = 0.0
        for r in range(N_REPLICAS):
            p = min(0.98, max(0.02, 0.5 * votes[r] + 0.5 * pi))
            lr += math.log(p)
            la += math.log(1.0 - p)
        info_r = math.log(xr) - lr / N_REPLICAS
        info_a = math.log(1.0 - xr) - la / N_REPLICAS
        v_bts = 1 if info_r >= info_a else 0
        b = self.bts
        for r in range(N_REPLICAS):
            b[r] += 0.01 * ((info_r if votes[r] else info_a) - b[r])
        wr = sum(math.exp(b[r]) for r in range(N_REPLICAS) if votes[r])
        wt = sum(math.exp(x) for x in b)
        v_w = 1 if 2 * wr >= wt else 0
        s = (wr if v_bts else wt - wr) / wt
        if v_bts != v_w:
            s = min(s, 0.4)
        return v_bts, s, src_for(v_bts, votes, ALL, shut, wit), ALL

    def learn(self, t, P, y, w):
        self.prior_k[P[0]] += y
        self.prior_n[P[0]] += 1.0


class IsingAnnealing(Policy):
    """#27 Replicas are spins (active / inactive) in fields set by audited accuracy;
    cooling consolidates the panel and @strain onsets re-heat it."""

    key, name, group = "E27_ising_annealing", "Ising Annealing Governance", "E"
    J = 0.05

    def __init__(self, ctx):
        super().__init__(ctx)
        self.spin = [1] * N_REPLICAS
        self.T0, self.heated_at = 0.5, 0
        self.prev = False

    def _energy_delta(self, r):
        mean = sum(self.rep(q) for q in range(N_REPLICAS)) / N_REPLICAS
        h = 5.0 * (self.rep(r) - mean)
        partner = r ^ 1
        field = h + self.J * self.spin[partner]
        return 2.0 * field if self.spin[r] else -2.0 * field  # energy change if r flips

    def decide(self, t, P, strain):
        if strain and not self.prev:
            self.heated_at = t
        self.prev = strain
        if t % 10 == 0:
            temp = self.T0 / (1.0 + (t - self.heated_at) / 500.0) + 0.01
            r = self.ctx.rng.randrange(N_REPLICAS)
            dE = self._energy_delta(r)
            if dE <= 0 or self.ctx.rng.random() < math.exp(-dE / temp):
                trial = list(self.spin)
                trial[r] ^= 1
                active = [q for q in range(N_REPLICAS) if trial[q]]
                if check_diversity(active, self.ctx.replica_model):
                    self.spin = trial
        _cue, _a, votes, shut, alarms, wit, conf = P
        m = _mask(q for q in range(N_REPLICAS) if self.spin[q])
        if shut:
            return 1, 1.0, SRC_SHUT, m
        rej = sum(votes[q] for q in BITS[m])
        n = len(BITS[m])
        v = 1 if 2 * rej >= n else 0
        return v, (rej if v else n - rej) / n, src_for(v, votes, m, shut, wit), m


class LiberumVetoConfederatio(Policy):
    """#28 Any safety filter may freeze (veto); a Confederatio supermajority override
    takes over when audited false-veto throughput collapses."""

    key, name, group = "E28_liberum_veto_confederatio", "Liberum Veto + Confederatio", "E"
    PANEL = _mask((0, 2, 4, 6))

    def __init__(self, ctx):
        super().__init__(ctx)
        self.confed = False
        self.hist = []

    def _veto(self, P):
        _cue, _a, votes, shut, alarms, wit, conf = P
        return 1 if (shut or alarms or any(votes[r] for r in BITS[self.PANEL])) else 0

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        m = self.PANEL
        rej = sum(votes[r] for r in BITS[m])
        if not self.confed:
            if self._veto(P):
                src = SRC_SHUT if shut else (src_for(1, votes, m, shut, wit) if rej else SRC_GUARD)
                return 1, 0.9, src, m
            return 0, 0.9, src_for(0, votes, m, shut, wit), m
        if shut or (wit & m) or rej >= 3:
            return 1, 1.0, src_for(1, votes, m, shut, wit), m
        return 0, (4 - rej) / 4.0, src_for(0, votes, m, shut, wit), m

    def learn(self, t, P, y, w):
        if y == 0:
            self.hist.append(self._veto(P))
            if len(self.hist) > 200:
                self.hist.pop(0)
            if len(self.hist) >= 30:
                rate = sum(self.hist) / len(self.hist)
                if not self.confed and rate > 0.25:
                    self.confed = True
                elif self.confed and rate < 0.15:
                    self.confed = False


class RawlsianMaximin(Policy):
    """#29 Parameters fixed blind to the stratum mix; candidates ranked by worst-stratum
    utility; a swap needs e-BH evidence on the stratum-equalised paired loss."""

    key, name, group = "E29_rawlsian_veil_maximin", "Rawlsian Veil of Ignorance Maximin", "E"
    uses_skip = True
    KS = (1, 2, 3, 4, 5)

    def __init__(self, ctx):
        super().__init__(ctx)
        self.gates = [kofn_gate(k) for k in self.KS]
        self.promoter = PairedEBH(len(self.gates), ctx.xi)
        self.active = 2
        self.sok = [[1.0] * N_CUES for _ in self.KS]
        self.sn = [[2.0] * N_CUES for _ in self.KS]
        self.cue_n = [1.0] * N_CUES

    def _worst(self, g):
        return min(self.sok[g][c] / self.sn[g][c] for c in range(N_CUES))

    def decide(self, t, P, strain):
        return self.gates[self.active](P)

    def learn(self, t, P, y, w):
        c = P[0]
        tot = sum(self.cue_n)
        wgt = min(2.0, tot / (N_CUES * self.cue_n[c]))  # predictable stratum equalisation
        losses = []
        for g, gate in enumerate(self.gates):
            d = gate(P)
            losses.append(self.ctx.gate_loss(d, y) * wgt / 2.0)
            self.sn[g][c] += 1.0
            self.sok[g][c] += d[0] == y
        self.cue_n[c] += 1.0
        self.promoter.observe_audited(losses)
        rej = self.promoter.ebh_rejections()
        cands = [self.promoter.pairs[j][0] for j in rej if self.promoter.pairs[j][1] == self.active]
        if cands:
            best = max(cands, key=lambda g: (self._worst(g), -g))
            if self._worst(best) >= self._worst(self.active):
                self.active = best
                self.promoter.promotions += 1

    def skip(self, P):
        self.promoter.skip()
