import importlib
import sys
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def _block_langgraph():
    saved = {}
    for name in list(sys.modules):
        if name == "langgraph" or name.startswith("langgraph."):
            saved[name] = sys.modules.pop(name)
    sys.modules["langgraph"] = None
    return saved


def _restore_langgraph(saved: dict) -> None:
    sys.modules.pop("langgraph", None)
    sys.modules.update(saved)


class ImportWithoutLangGraphTests(unittest.TestCase):
    def test_saphan_agent_imports_when_langgraph_is_blocked(self):
        saved = _block_langgraph()
        saved_own = {}
        for name in list(sys.modules):
            if name == "saphan_agent" or name.startswith("saphan_agent."):
                saved_own[name] = sys.modules.pop(name)
        try:
            import saphan_agent

            self.assertIsNotNone(saphan_agent)
            self.assertNotIn("saphan_agent.langgraph", sys.modules)
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module("langgraph")
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module("saphan_agent.langgraph")
        finally:
            _restore_langgraph(saved)
            # Put back the modules other tests already hold references to, so a class
            # imported earlier and the one a later import returns are the same object.
            for name in list(sys.modules):
                if name == "saphan_agent" or name.startswith("saphan_agent."):
                    del sys.modules[name]
            sys.modules.update(saved_own)
        for name, module in saved_own.items():
            self.assertIs(sys.modules.get(name), module)


if __name__ == "__main__":
    unittest.main()
