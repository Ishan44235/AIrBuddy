"""RiskNet: a monotone-by-construction risk head.

Same philosophy as your ControlNet: a constraint you can enforce in the
ARCHITECTURE needs no loss term and can never be violated, in training or in
the cockpit.

    logit = bias(z) + gate(z) * mono(m)

    m      the MONO features, already sign-flipped so bigger = riskier
    z      every other input (pilot hours, night, density altitude, ...)
    mono   only NON-NEGATIVE weights and INCREASING activations
           -> non-decreasing in every m
    gate   softplus(.) >= 0, so pilot context can scale the weather risk
           (a 20-hour student vs a 2,000-hour CFI) but never flip its sign

Result: a lower ceiling, lower visibility, more crosswind or a thunderstorm
can NEVER lower the score, for any pilot, at any point in training.
"""
import torch
import torch.nn as nn
import torch.nn.functional as F


class PosLinear(nn.Module):
    """Linear layer whose weights are softplus(raw) >= 0."""

    def __init__(self, in_dim, out_dim):
        super().__init__()
        # softplus(-2) ~ 0.13: small positive start, like a normal init
        self.raw = nn.Parameter(torch.randn(out_dim, in_dim) * 0.5 - 2.0)
        self.bias = nn.Parameter(torch.zeros(out_dim))

    def forward(self, x):
        return F.linear(x, F.softplus(self.raw), self.bias)


class MonotoneBranch(nn.Module):
    """Non-decreasing in every input. Weights pass through softplus (>= 0),
    activations are increasing (tanh, softplus)."""

    def __init__(self, n_in, per_feat=8, joint=32):
        super().__init__()
        self.w1 = nn.Parameter(torch.randn(n_in, per_feat) * 0.5 - 1.0)
        self.b1 = nn.Parameter(torch.randn(n_in, per_feat) * 0.5)
        self.w2 = nn.Parameter(torch.randn(n_in, per_feat) * 0.5 - 2.0)
        self.joint = nn.Sequential(PosLinear(n_in, joint), nn.Softplus(), PosLinear(joint, 1))

    def forward(self, m):                                    # m: (B, n_in)
        h = torch.tanh(m.unsqueeze(-1) * F.softplus(self.w1) + self.b1)   # (B, n_in, per_feat)
        additive = (h * F.softplus(self.w2)).sum(dim=(1, 2))
        return additive.unsqueeze(1) + self.joint(m)


class RiskNet(nn.Module):
    def __init__(self, in_dim, mono_idx, hidden=64, mono_hidden=32, dropout=0.15):
        super().__init__()
        mono_idx = sorted(int(i) for i in mono_idx)
        free_idx = [i for i in range(in_dim) if i not in set(mono_idx)]
        self.register_buffer("mono_idx", torch.tensor(mono_idx, dtype=torch.long))
        self.register_buffer("free_idx", torch.tensor(free_idx, dtype=torch.long))

        # Monotone branch = per-feature shape functions + a joint term.
        #   additive: one small increasing curve per feature (no cross-feature
        #             saturation, so one bad factor still counts when others are bad)
        #   joint:    lets bad factors compound (low ceiling AND gusts)
        self.mono = MonotoneBranch(len(mono_idx), per_feat=8, joint=mono_hidden)
        # Free branch: anything goes (LayerNorm is safe here: no mono inputs)
        self.trunk = nn.Sequential(
            nn.LayerNorm(len(free_idx), eps=1e-6),
            nn.Linear(len(free_idx), hidden), nn.SiLU(), nn.Dropout(dropout),
            nn.Linear(hidden, hidden // 2), nn.SiLU(),
        )
        self.bias_head = nn.Linear(hidden // 2, 1)
        self.gate_head = nn.Linear(hidden // 2, 1)

    def forward(self, x):
        m = x.index_select(1, self.mono_idx)
        z = self.trunk(x.index_select(1, self.free_idx))
        gate = F.softplus(self.gate_head(z)) + 1e-3     # strictly positive
        return (self.bias_head(z) + gate * self.mono(m)).squeeze(1)   # logits


@torch.no_grad()
def monotonicity_violations(model, x, step=0.5):
    """Diagnostic, like your accel_pk / yawrate_pk: should print 0.0 because
    the property is structural. Non-zero means the wiring is wrong."""
    model.eval()
    base = model(x)
    worst = 0.0
    for j in model.mono_idx.tolist():
        xp = x.clone()
        xp[:, j] += step                       # one 'riskier' step, normalised units
        drop = (base - model(xp)).clamp_min(0).max().item()
        worst = max(worst, drop)
    return worst
