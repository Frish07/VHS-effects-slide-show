import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vhs_editor.portable import configure_tk_paths


class PortableTests(unittest.TestCase):
    def test_explicit_bundled_paths_override_stale_environment(self):
        with tempfile.TemporaryDirectory(prefix="VHS перенос ") as directory:
            base = Path(directory)
            for name in ("_tcl_data/init.tcl", "_tk_data/tk.tcl", "_tk_data/ttk/ttk.tcl"):
                p = base / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("test", encoding="utf-8")
            with patch.dict(os.environ, {"TCL_LIBRARY": "old-Tcl", "TK_LIBRARY": "old-Tk", "TCLLIBPATH": "old-packages"}):
                tcl, tk = configure_tk_paths(base)
                self.assertEqual(os.environ["TCL_LIBRARY"], str(tcl))
                self.assertEqual(os.environ["TK_LIBRARY"], str(tk))
                self.assertNotIn("TCLLIBPATH", os.environ)

    def test_missing_tk_scripts_fails_with_clear_message(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "_tcl_data").mkdir()
            (base / "_tcl_data/init.tcl").write_text("test", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, r"tk\.tcl"):
                configure_tk_paths(base)


if __name__ == "__main__":
    unittest.main()
