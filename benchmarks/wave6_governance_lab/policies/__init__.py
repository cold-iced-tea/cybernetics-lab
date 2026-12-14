"""Registry of the 29 Wave 6 governance architectures, in catalog order."""

from __future__ import annotations

from .group_a import MixedControlPlane, StaticMonarch, UnfencedEXP3, UnweightedMajority
from .group_b import (AthenianSortition, HaudenosauneeCouncils, QuakerConsent, RomanConsulsTribune,
                      SwissCantonalSunset, VenetianDoge)
from .group_c import AnathemConcent, CultureMinds, DispossessedSyndicates, DuneTripod, TerraIgnotaHives
from .group_d import AdversarialWitnessCourt, ImmuneMemoryDecay, ProperScoringFutarchy, QuadraticConviction
from .group_e import (BayesianTruthSerum, HoneybeeQuorum, IsingAnnealing, LiberumVetoConfederatio,
                      LiquidDelegation, MinorityReportStaking, PirateArticles, PromotorFidei, RawlsianMaximin,
                      ViableSystemAlgedonic)

POLICIES = (
    StaticMonarch, UnweightedMajority, UnfencedEXP3, MixedControlPlane,
    AthenianSortition, VenetianDoge, RomanConsulsTribune, QuakerConsent, HaudenosauneeCouncils, SwissCantonalSunset,
    AnathemConcent, CultureMinds, TerraIgnotaHives, DispossessedSyndicates, DuneTripod,
    ProperScoringFutarchy, QuadraticConviction, AdversarialWitnessCourt, ImmuneMemoryDecay,
    HoneybeeQuorum, LiquidDelegation, ViableSystemAlgedonic, MinorityReportStaking, PromotorFidei,
    PirateArticles, BayesianTruthSerum, IsingAnnealing, LiberumVetoConfederatio, RawlsianMaximin,
)
BY_KEY = {p.key: p for p in POLICIES}
CONTROL_KEY = MixedControlPlane.key
UNFENCED_KEY = UnfencedEXP3.key

assert len(POLICIES) == 29 and len(BY_KEY) == 29
