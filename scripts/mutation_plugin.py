"""pytest plugin used only by mutation_probe.py: turn off Hypothesis shrinking.

A mutant that breaks a property would otherwise spend minutes shrinking the failing example. For mutation scoring we
only need to know that the test failed.

Tests that carry their own `@settings(...)` copy the active profile when their module is imported, so changing the
profile after collection is too late. Instead this plugin (loaded before any test module) registers a profile called
`ci-noshrink` that is the `ci` profile in `tests/support/profiles.py` minus the shrink phase, and the probe sets
SCW_HYPOTHESIS_PROFILE=ci-noshrink so `support` loads it at import time, before any `@settings` is built.
Keep the numbers below equal to the `ci` profile.
"""
from hypothesis import HealthCheck, Phase, settings

settings.register_profile(
    'ci-noshrink', max_examples=100, derandomize=True, deadline=None, database=None, print_blob=True,
    suppress_health_check=[HealthCheck.too_slow], phases=[Phase.explicit, Phase.reuse, Phase.generate])
