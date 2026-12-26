"""Shared isolation: no real browser, daemon, cache file or cooldown leaks between tests."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from china_search import bridge, opencli, service, store

RELEASED = "Browser session tab lease released"


class OfflineRuntime:
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory(prefix="china-search-test-")
        self.addCleanup(folder.cleanup)
        for target, name, value in ((store, "database_path", lambda: Path(folder.name) / "cache.sqlite3"),
                                    (bridge, "ensure_ready", lambda record=None: {"extensionConnected": True}),
                                    (opencli, "command_prefix", lambda: ["opencli"])):
            started = patch.object(target, name, value)
            started.start()
            self.addCleanup(started.stop)
        service._cooldowns.clear()
        self.addCleanup(service._cooldowns.clear)
