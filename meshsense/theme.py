BG = "#0e1217"
PANEL = "#151b23"
PANEL_2 = "#1b232d"
BORDER = "#263140"
TEXT = "#e6edf3"
MUTED = "#8b98a9"
ACCENT = "#4c9aff"
OK = "#3fb950"
WARN = "#e3a008"
BAD = "#f85149"
IDLE = "#5b6776"

SERIES = ["#4c9aff", "#3fb950", "#e3a008", "#bc8cff", "#ff7b72", "#56d4dd"]
NODE_COLORS = ["#4c9aff", "#3fb950", "#e3a008", "#bc8cff", "#ff7b72", "#56d4dd", "#f778ba", "#ffa657", "#7ee787", "#a5d6ff"]
SEV_COLOR = {-1: BORDER, 0: OK, 1: WARN, 2: BAD}

QSS = f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
QToolBar {{ background: {PANEL}; border: none; border-bottom: 1px solid {BORDER}; padding: 6px 10px; spacing: 8px; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#h1 {{ font-size: 20px; font-weight: 600; }}
QLabel#section {{ color: {MUTED}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
QPushButton, QComboBox, QLineEdit, QDoubleSpinBox {{
    background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 10px; min-height: 20px; }}
QPushButton:hover, QComboBox:hover {{ border-color: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: #06101f; font-weight: 600; }}
QPushButton#danger {{ background: {BAD}; border-color: {BAD}; color: #fff; font-weight: 600; }}
QPushButton[seg="true"] {{ border-radius: 0; padding: 4px 12px; margin-left: -1px; }}
QPushButton[seg="true"]:checked {{ background: {ACCENT}; color: #06101f; border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL_2}; selection-background-color: {ACCENT}; border: 1px solid {BORDER}; }}
QLabel#pill {{ border-radius: 10px; padding: 3px 12px; background: {PANEL_2}; border: 1px solid {BORDER}; }}
QLabel#pill[state="connected"] {{ color: {OK}; border-color: {OK}; }}
QLabel#pill[state="connecting"] {{ color: {WARN}; border-color: {WARN}; }}
QLabel#pill[state="error"] {{ color: {BAD}; border-color: {BAD}; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#card:hover {{ border-color: {ACCENT}; }}
QFrame#card[selected="true"] {{ border: 1px solid {ACCENT}; background: {PANEL_2}; }}
QFrame#tile {{ background: {PANEL}; border: 1px solid {BORDER}; border-left: 4px solid {BORDER}; border-radius: 8px; }}
QFrame#tile[sev="0"] {{ border-left-color: {OK}; }}
QFrame#tile[sev="1"] {{ border-left-color: {WARN}; }}
QFrame#tile[sev="2"] {{ border-left-color: {BAD}; }}
QLabel#tileValue {{ font-size: 26px; font-weight: 600; }}
QFrame#banner[sev="1"] {{ background: #3a2d05; border: 1px solid {WARN}; border-radius: 8px; }}
QFrame#banner[sev="2"] {{ background: #3d1412; border: 1px solid {BAD}; border-radius: 8px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{ background: {PANEL}; padding: 6px 10px; border-bottom: 1px solid {BORDER}; }}
QPlainTextEdit {{ background: {PANEL}; border: none; font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace; font-size: 12px; color: {MUTED}; }}
QDialog {{ background: {BG}; }}
QSpinBox {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 8px; min-height: 20px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {BORDER}; border-radius: 4px; background: {PANEL_2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QTreeWidget, QTableWidget {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; gridline-color: {BORDER}; alternate-background-color: {PANEL_2}; }}
QTreeWidget::item {{ padding: 3px 2px; }}
QTreeWidget::item:selected, QTableWidget::item:selected {{ background: {ACCENT}; color: #06101f; }}
QHeaderView::section {{ background: {PANEL_2}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER}; padding: 5px 8px; font-weight: 600; }}
QSplitter::handle {{ background: {BG}; }}
QMenu {{ background: {PANEL_2}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT}; color: #06101f; }}
QPushButton[flat="true"] {{ border: none; background: transparent; color: {MUTED}; padding: 2px 6px; }}
QPushButton[flat="true"]:hover {{ color: {TEXT}; }}
QFrame#topbar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
QLabel#brand {{ font-size: 16px; font-weight: 700; letter-spacing: 0.5px; }}
QPushButton[nav="true"] {{ background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0; padding: 6px 14px; color: {MUTED}; font-weight: 600; }}
QPushButton[nav="true"]:hover {{ color: {TEXT}; }}
QPushButton[nav="true"]:checked {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QPushButton#chip {{ border-radius: 13px; padding: 4px 14px; background: {PANEL_2}; border: 1px solid {BORDER}; color: {MUTED}; }}
QPushButton#chip[state="connected"] {{ color: {OK}; border-color: {OK}; }}
QPushButton#chip[state="connecting"], QPushButton#chip[state="reconnecting"] {{ color: {WARN}; border-color: {WARN}; }}
QPushButton#chip[state="error"] {{ color: {BAD}; border-color: {BAD}; }}
QLabel#pill[state="reconnecting"] {{ color: {WARN}; border-color: {WARN}; }}
QFrame#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QListWidget#settingsnav {{ background: transparent; border: none; outline: none; }}
QListWidget#settingsnav::item {{ padding: 9px 12px; border-radius: 6px; color: {MUTED}; }}
QListWidget#settingsnav::item:selected {{ background: {PANEL_2}; color: {TEXT}; border-left: 3px solid {ACCENT}; }}
QListWidget#settingsnav::item:hover {{ color: {TEXT}; }}
QHeaderView {{ background: {PANEL_2}; border: none; }}
QTableCornerButton::section {{ background: {PANEL_2}; border: none; }}
QPushButton:disabled, QLineEdit:disabled {{ color: #5b6776; }}
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 6px; }}
"""
