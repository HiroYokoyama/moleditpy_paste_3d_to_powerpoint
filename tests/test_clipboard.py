import pytest

pytest.importorskip("PySide6")

from paste_3d_to_powerpoint import clipboard  # noqa: E402


def test_mime_data_uses_native_windows_format_names(qapp):
    from PySide6.QtGui import QImage

    image = QImage(4, 4, QImage.Format.Format_RGB888)
    mime = clipboard.build_mime_data(b"GVML", b"glTF-bytes", image)
    formats = mime.formats()
    assert 'application/x-qt-windows-mime;value="Art::GVML ClipFormat"' in formats
    assert 'application/x-qt-windows-mime;value="model/gltf-binary"' in formats
    assert bytes(mime.data(clipboard.windows_mime(clipboard.GVML_FORMAT))) == b"GVML"
    assert bytes(mime.data(clipboard.GLTF_FORMAT)) == b"glTF-bytes"
    assert mime.hasImage()


def test_mime_data_without_preview_image(qapp):
    assert not clipboard.build_mime_data(b"g", b"b").hasImage()


def test_screenshot_failure_returns_none():
    class Broken:
        def screenshot(self, *args, **kwargs):
            raise RuntimeError("no render window")

    assert clipboard.screenshot_image(Broken()) is None


@pytest.mark.parametrize(
    "platform,owned,fails",
    [
        ("win32", False, True),
        ("win32", True, False),
        ("linux", False, False),
    ],
)
def test_refused_clipboard_data_is_an_error(monkeypatch, platform, owned, fails):
    """Qt only logs a refused OleSetClipboard, so ask whether the data is there."""
    from PySide6 import QtWidgets

    class FakeClipboard:
        def setMimeData(self, mime):
            pass

        def ownsClipboard(self):
            return owned

    monkeypatch.setattr(
        QtWidgets.QApplication, "clipboard", staticmethod(lambda: FakeClipboard())
    )
    monkeypatch.setattr(clipboard.sys, "platform", platform)
    if fails:
        with pytest.raises(RuntimeError, match="did not accept"):
            clipboard.copy_to_clipboard(b"g", b"b")
    else:
        clipboard.copy_to_clipboard(b"g", b"b")
