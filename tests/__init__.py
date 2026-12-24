"""Tests for the Tapo / Kasa integration."""

import pytest

# The shared layers of the platform tests assert like the tests themselves:
# pytest explains their failures once it rewrites their assertions, which it
# does for a module registered before its first import.
pytest.register_assert_rewrite("tests.platform_layers")
