"""pytest plugin used only by mutation_probe.py: turn off Hypothesis shrinking.

A mutant that breaks a property would otherwise spend minutes shrinking the failing example. For mutation scoring
we only need to know that the test failed. The `ci` examples (derandomized, 100 per test) are unchanged.
"""
from hypothesis import Phase, settings


def pytest_collection_finish(session):
    base = settings.get_profile('ci')
    settings.register_profile('ci-noshrink', base, phases=[Phase.explicit, Phase.reuse, Phase.generate])
    settings.load_profile('ci-noshrink')
