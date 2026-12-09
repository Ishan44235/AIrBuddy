"""Domain-knowledge loss terms, ramped in like your PhysicsConstraints.

Monotonicity is NOT here: RiskNet enforces it structurally. What is here is
knowledge the architecture cannot express on its own:

    imc_floor   Rows in IMC (ceiling < 1,000 ft or vis < 3 SM) should score
                at least as high as a typical CONTROL row in the same batch.
                A VFR pilot flying in IMC is never 'ordinary conditions'.
                Hinge on the logit, so it only bites when it is violated.
"""
import torch
import torch.nn as nn
import torch.nn.functional as F

from torch_config import IMC_CEIL_FT, IMC_VIS_SM, W_IMC_FLOOR, IMC_MARGIN


class RiskConstraints(nn.Module):
    def forward(self, logits, y, aux, scale=1.0):
        ceil, vis = aux[:, 0], aux[:, 1]
        imc = ((ceil < IMC_CEIL_FT) | (vis < IMC_VIS_SM)).float()
        ctrl = y < 0.5

        # reference = median logit of control rows in this batch (no gradient)
        ref = logits[ctrl].detach().median() if ctrl.sum() >= 8 else logits.detach().median()
        viol = F.relu(ref + IMC_MARGIN - logits) ** 2
        imc_floor = (viol * imc).sum() / imc.sum().clamp_min(1.0)

        total = scale * W_IMC_FLOOR * imc_floor
        parts = {"imc_floor": imc_floor.detach(), "imc_frac": imc.mean().detach()}
        return total, parts
