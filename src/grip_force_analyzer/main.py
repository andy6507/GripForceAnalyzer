"""Application entry point."""

import sys

from PySide6.QtWidgets import QApplication

from grip_force_analyzer.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("GripForceAnalyzer")
    app.setOrganizationName("GripForceAnalyzer")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
