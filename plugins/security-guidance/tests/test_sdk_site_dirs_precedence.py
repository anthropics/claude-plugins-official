import importlib.machinery
import os
import sys
import tempfile
import unittest

HOOKS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "hooks")
)
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import _base  # noqa: E402
import llm  # noqa: E402


class TestSdkSiteDirsPrecedence(unittest.TestCase):
    def test_venv_precedes_target_libs_on_syspath(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv_sp = os.path.join(tmp, "agent-sdk-venv", "lib", "python3.12", "site-packages")
            target_libs = os.path.join(tmp, "agent-sdk-libs")
            os.makedirs(os.path.join(venv_sp, "claude_agent_sdk"), exist_ok=True)
            os.makedirs(os.path.join(target_libs, "claude_agent_sdk"), exist_ok=True)
            for d in (venv_sp, target_libs):
                with open(os.path.join(d, "claude_agent_sdk", "__init__.py"), "w", encoding="utf-8"):
                    pass
            candidates = _base.agent_sdk_site_dirs(tmp)
            self.assertGreaterEqual(len(candidates), 2)

            orig_path = list(sys.path)
            try:
                sys.path[:] = [p for p in sys.path if p not in candidates]
                added = llm._inject_agent_sdk_venv_into_syspath(tmp)
                self.assertTrue(added)
                spec = importlib.machinery.PathFinder.find_spec("claude_agent_sdk")
                self.assertIsNotNone(spec)
                self.assertTrue(
                    os.path.abspath(spec.origin).startswith(os.path.abspath(venv_sp)),
                    f"Expected venv {venv_sp} to win, got {spec.origin}",
                )
            finally:
                sys.path[:] = orig_path


if __name__ == "__main__":
    unittest.main()
