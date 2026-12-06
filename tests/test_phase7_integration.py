"""
VISION Phase 7 Integration, Portability, Logging, Startup & Single-Instance Tests
"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.diagnostics as diag
import modules.startup as startup
from modules.instance_lock import acquire_instance_lock, release_instance_lock


def run_phase7_tests():
    tmp_dir = tempfile.mkdtemp(prefix="Vision Phase7 Space Test ")
    try:
        # 1. Logging & Sensitive Redaction (in dir with spaces)
        print("=== 1. LOGGING & REDACTION (PATH WITH SPACES) ===")
        log_dir = os.path.join(tmp_dir, "logs dir")
        logger = diag.setup_logging(log_dir=log_dir, level_name="INFO")
        logger.info("Test startup with api_key=SECRET123 and sk-abcdefghijklmnopqrstuvwxyz123456")
        for h in logger.handlers:
            h.flush()
        log_file = os.path.join(log_dir, "vision.log")
        assert os.path.isfile(log_file)
        content = open(log_file, "r", encoding="utf-8").read()
        assert "SECRET123" not in content and "sk-abcdefghijklmnopqrstuvwxyz" not in content, content
        assert "[REDACTED]" in content and "[REDACTED_KEY]" in content
        print("LOGGING & REDACTION PASSED")

        # 2. Dependency Validation & Diagnostics
        print("\n=== 2. DEPENDENCY VALIDATION & DIAGNOSTICS ===")
        deps = diag.validate_dependencies()
        assert deps["ok"] is True, deps
        d_rep = diag.run_diagnostics(check_hardware=False)
        assert d_rep["memory_db_ok"] is True and d_rep["config_exists"] is True
        print("DIAGNOSTICS PASSED")

        # 3. Single-Instance Mutex Lock
        print("\n=== 3. SINGLE-INSTANCE LOCK ===")
        test_mutex = "VisionAI_Phase7_Test_Mutex_9911"
        assert acquire_instance_lock(test_mutex) is True
        assert acquire_instance_lock(test_mutex) is False, "Second instance should be rejected!"
        release_instance_lock()
        assert acquire_instance_lock(test_mutex) is True, "Re-acquire after release should succeed!"
        release_instance_lock()
        print("SINGLE-INSTANCE LOCK PASSED")

        # 4. Windows Startup Automation (Isolated override dir)
        print("\n=== 4. STARTUP AUTOMATION (ISOLATED DIR) ===")
        st_dir = os.path.join(tmp_dir, "Startup")
        assert startup.is_startup_enabled(override_dir=st_dir) is False
        ok_en, _ = startup.enable_startup(override_dir=st_dir)
        assert ok_en and startup.is_startup_enabled(override_dir=st_dir) is True
        ok_dis, _ = startup.disable_startup(override_dir=st_dir)
        assert ok_dis and startup.is_startup_enabled(override_dir=st_dir) is False
        print("STARTUP AUTOMATION PASSED")

        # 5. Launcher Portability & Safety Checks
        print("\n=== 5. LAUNCHER PORTABILITY & SAFETY ===")
        vbs_txt = open("run_vision_silent.vbs", "r", encoding="utf-8").read()
        assert "Downloads\\Vision" not in vbs_txt and "syeda" not in vbs_txt.lower()
        stop_txt = open("stop_vision.bat", "r", encoding="utf-8").read()
        assert "taskkill /F /IM pythonw.exe" not in stop_txt
        assert "vision.py" in stop_txt and "interface.py" in stop_txt
        print("LAUNCHER PORTABILITY & SAFETY PASSED")

        print("\n[SUCCESS] All Phase 7 tests PASSED!")
    finally:
        # Close file handlers pointing to tmp_dir before cleanup
        logger = diag.get_logger("vision")
        for h in list(logger.handlers):
            try:
                h.close()
                logger.removeHandler(h)
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_phase7_tests()
