import json
from datetime import date

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QComboBox

from manager_rifiuti.app import MainWindow, ReviewDialog, SettingsDialog, read_backup, write_backup
from manager_rifiuti.models import WASTE_NAMES, Collection
from manager_rifiuti.recognizer import RecognitionResult


def make_dialog(qtbot):
    result = RecognitionResult(
        collections=[
            Collection(date(2026, 7, 2), "O"),
            Collection(date(2026, 7, 3), "P"),
        ],
        detected_year=2026,
        months=[7, 8, 9, 10, 11, 12],
    )
    dialog = ReviewDialog([result])
    qtbot.addWidget(dialog)
    return dialog


def test_review_selects_all_waste_types_by_default(qtbot):
    dialog = make_dialog(qtbot)

    assert [checkbox.text() for checkbox in dialog.waste_checks.values()] == list(
        WASTE_NAMES.values()
    )
    assert all(checkbox.isChecked() for checkbox in dialog.waste_checks.values())


def test_review_shows_names_instead_of_codes(qtbot):
    dialog = make_dialog(qtbot)

    selector = dialog.table.cellWidget(0, 1)
    assert isinstance(selector, QComboBox)
    assert selector.currentText() == "Organico"
    assert selector.currentData() == "O"


def test_disabling_a_type_excludes_only_its_rows(qtbot):
    dialog = make_dialog(qtbot)

    dialog.waste_checks["O"].setChecked(False)
    dialog.table.item(0, 2).setCheckState(Qt.Checked)

    assert dialog.table.item(1, 2).checkState() == Qt.Checked
    assert [(item.day, item.waste) for item in dialog.collections()] == [(date(2026, 7, 3), "P")]


def test_type_change_targets_current_row_after_an_earlier_row_is_removed(qtbot):
    dialog = make_dialog(qtbot)
    dialog.waste_checks["O"].setChecked(False)
    dialog.table.removeRow(0)

    selector = dialog.table.cellWidget(0, 1)
    assert isinstance(selector, QComboBox)
    selector.setCurrentIndex(selector.findData("O"))

    assert dialog.table.item(0, 2).checkState() == Qt.Unchecked


def test_backup_contains_all_reviewed_collections(tmp_path):
    path = tmp_path / "backup" / "raccolte-2026.json"
    collections = [
        Collection(date(2026, 8, 10), "O"),
        Collection(date(2026, 8, 10), "I"),
        Collection(date(2026, 8, 10), "TS"),
    ]

    write_backup(path, 2026, collections)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["year"] == 2026
    assert [(item["day"], item["waste"]) for item in payload["collections"]] == [
        ("2026-08-10", "O"),
        ("2026-08-10", "I"),
        ("2026-08-10", "TS"),
    ]

    year, restored = read_backup(path)
    assert year == 2026
    assert restored == sorted(collections)


def test_settings_can_remember_home_assistant_id(qtbot, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    dialog = SettingsDialog(settings, "id-da-salvare")
    qtbot.addWidget(dialog)
    dialog.remember_id.setChecked(True)

    dialog.save()

    assert settings.value("homeassistant/remember_webhook", False, type=bool)
    assert settings.value("homeassistant/webhook_id") == "id-da-salvare"


def test_disabling_remember_removes_stored_id(qtbot, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    settings.setValue("homeassistant/webhook_id", "vecchio-id")
    settings.setValue("homeassistant/remember_webhook", True)
    dialog = SettingsDialog(settings, "vecchio-id")
    qtbot.addWidget(dialog)
    dialog.remember_id.setChecked(False)

    dialog.save()

    assert not settings.value("homeassistant/remember_webhook", True, type=bool)
    assert settings.value("homeassistant/webhook_id") is None


def test_main_window_exposes_home_assistant_reset_button(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.clear_remote.text() == "Azzera Home Assistant"
    assert window.clear_remote.objectName() == "Danger"


def test_full_year_upload(qtbot, monkeypatch, tmp_path):
    import threading
    from datetime import timedelta
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from PySide6.QtWidgets import QMessageBox

    days = [Collection(date(2027, 1, 1) + timedelta(days=i), "O") for i in range(365)]
    dialog = ReviewDialog([
        RecognitionResult(collections=part, detected_year=2027)
        for part in (days[:181], days[181:])
    ])
    qtbot.addWidget(dialog)
    backup = tmp_path / "2027.json"
    write_backup(backup, dialog.year.value(), dialog.collections())
    window = MainWindow()
    qtbot.addWidget(window)
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(backup), ""))
    window.import_backup.click()
    assert window.edit_calendar.isEnabled()
    window.webhook.setText("test")
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true,"count":365}')

    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: None)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 5
        thread = threading.Thread(target=server.handle_request)
        thread.start()
        window.ha_url.setText(f"http://127.0.0.1:{server.server_port}")
        # Never enter the native macOS cursor conversion that caused SIGSEGV.
        import pytest
        from PySide6.QtWidgets import QApplication
        monkeypatch.setattr(QApplication, "setOverrideCursor", lambda *_: pytest.fail("Native cursor override"))
        window.send.click()
        qtbot.waitUntil(lambda: window.sender_thread is None)
        thread.join()
    assert received == [("/api/webhook/test", {
        "year": 2027, "collections": [day.to_dict() for day in days]
    })]
    assert "confermato 365" in window.status.text()
    assert window.centralWidget().isEnabled()


def test_empty_webhook_response_is_not_success(monkeypatch):
    import httpx
    import pytest

    from manager_rifiuti.homeassistant import upload

    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: httpx.Response(200))
    with pytest.raises(ValueError, match="non confermato"):
        upload("http://localhost", "test", 2027, [Collection(date(2027, 1, 1), "O")])


def test_separate_file_selections_keep_both_pages(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.set_files(["prima.png"])
    window.set_files(["seconda.jpg"])
    assert window.paths == ["prima.png", "seconda.jpg"]
    assert window.images_metric.value.text() == "2"


def test_validate_semesters():
    import pytest

    from manager_rifiuti.app import validate_pages

    pages = [RecognitionResult(
        collections=[Collection(date(2027, month, 1), "O") for month in range(first, first+6)],
        detected_year=2027,
    ) for first in (1, 7)]
    validate_pages(pages[::-1])
    with pytest.raises(ValueError, match="incompleto"):
        validate_pages([pages[0], pages[0]])
    pages[1].collections.pop()
    with pytest.raises(ValueError, match="incompleto"):
        validate_pages(pages)


def test_same_total_different_day_can_be_corrected(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    dialog = make_dialog(qtbot)
    backup = tmp_path / "calendar.json"
    reference = [Collection(date(2026, 7, 2), "O"), Collection(date(2026, 7, 7), "P")]
    write_backup(backup, 2026, reference)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(backup), ""))

    def accept(box):
        assert "Raccolte in più: 1. Mancanti: 1." in box.text()
        assert "03/07" in box.detailedText() and "07/07" in box.detailedText()
        for button in box.buttons():
            if button.text() == "Usa calendario JSON":
                button.click()

    monkeypatch.setattr(QMessageBox, "exec", accept)
    dialog.compare_json()
    assert dialog.collections() == reference


def test_review_shows_missing_metals_warning(qtbot):
    from PySide6.QtWidgets import QLabel

    pages = [RecognitionResult(collections=[Collection(date(2027, m, 1), "O")])
             for m in (1, 7)]
    dialog = ReviewDialog(pages)
    qtbot.addWidget(dialog)
    assert "Metalli rilevati: 0" in dialog.coverage.text()
    assert any("Nessuna raccolta di metalli" in w.text() for w in dialog.findChildren(QLabel))
