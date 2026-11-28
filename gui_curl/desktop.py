"""Host the Vue workbench in a native window without opening a local port."""

from base64 import b64decode
import json
import os
from pathlib import Path
import re
import sys
from threading import Event

from PySide6.QtCore import (
    QBuffer,
    QFile,
    QIODevice,
    QObject,
    QThreadPool,
    QTimer,
    QUrl,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import QCloseEvent, QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
    QWebEngineUrlRequestJob,
    QWebEngineUrlScheme,
    QWebEngineUrlSchemeHandler,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QWidget,
)

from .desktop_api import DesktopResult, execute_request
from .transport import MAX_RESPONSE_BODY


ASSETS_DIR = Path(__file__).resolve().parents[1] / "web" / "dist"
APP_URL = "guicurl://app/"
ASSET_NAME = re.compile(r"/assets/([A-Za-z0-9_-]+\.(js|css))")
MEDIA_TYPES = {"js": b"text/javascript", "css": b"text/css"}
SAVE_EXTENSIONS = {"json", "txt", "bin"}
STARTUP_TIMEOUT_MS = 20_000


def _is_app_url(url: QUrl) -> bool:
    """Check that a renderer request addresses only the bundled app origin.

    User information, port overrides, queries, and other origins are unnecessary
    for the static production build and are rejected.

    Args:
        url: The URL the renderer is about to load.

    Returns:
        True for the app's scheme and host with no extra authority or query.
    """
    return (
        url.scheme() == "guicurl"
        and url.host() == "app"
        and url.port() == -1
        and not url.userInfo()
        and not url.hasQuery()
    )


class AppResources(QWebEngineUrlSchemeHandler):
    """Serve only the compiled index, scripts, and styles to the renderer.

    The handler receives in-process Qt URL jobs, not HTTP requests on a socket.

    Args:
        assets_dir: Directory containing the built Vue index and assets.
        parent: Profile that owns the handler for the life of the window.
    """

    def __init__(self, assets_dir: Path, parent: QObject) -> None:
        """Store the fixed bundle location before the page can load anything.

        The resolved root keeps file selection independent of the working directory.

        Args:
            assets_dir: Directory containing the built index and assets.
            parent: Profile that owns this handler.
        """
        super().__init__(parent)
        self.assets_dir = assets_dir.resolve()

    def requestStarted(self, job: QWebEngineUrlRequestJob) -> None:
        """Reply to a supported app resource with local bytes.

        A job-owned buffer stays open until Qt has finished reading it. Unknown
        paths, other methods, and files outside the requested directory fail.

        Args:
            job: Qt request carrying the requested URL and method.
        """
        url = job.requestUrl()
        if not _is_app_url(url) or bytes(job.requestMethod()) != b"GET":
            job.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
            return
        path = url.path()
        match = ASSET_NAME.fullmatch(path)
        if path == "/":
            folder, name, media = self.assets_dir, "index.html", b"text/html"
        elif match:
            folder, name, media = (
                self.assets_dir / "assets",
                match[1],
                MEDIA_TYPES[match[2]],
            )
        else:
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        try:
            file = (folder / name).resolve()
            if file.parent != folder:
                raise FileNotFoundError
            data = file.read_bytes()
        except (OSError, RuntimeError):
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        buffer = QBuffer(job)
        buffer.setData(data)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(media, buffer)


class AppOnlyRequests(QWebEngineUrlRequestInterceptor):
    """Prevent renderer I/O outside the bundled app origin.

    The Python request engine is separate from the embedded page, so a response
    pasted or displayed in Vue cannot make the renderer contact another site.
    """

    def interceptRequest(self, info: QWebEngineUrlRequestInfo) -> None:
        """Block any renderer request that is not to the installed app resources.

        Qt applies this check before opening the connection or file.

        Args:
            info: Qt metadata for a pending renderer request.
        """
        if not _is_app_url(info.requestUrl()):
            info.block(True)


class WorkbenchPage(QWebEnginePage):
    """Keep the registered WebChannel bound to the one trusted page.

    The profile provides the same origin restrictions for scripts and styles;
    this check also prevents replacing the top-level page or loading frames.
    """

    def acceptNavigationRequest(
        self,
        url: QUrl,
        navigation_type: QWebEnginePage.NavigationType,
        is_main_frame: bool,
    ) -> bool:
        """Allow navigation only to the workbench's bundled entry page.

        Even local assets must not take over the page and its WebChannel.

        Args:
            url: Proposed navigation destination.
            navigation_type: Qt's reason for the navigation, which does not change the policy.
            is_main_frame: Whether the request is for the main document rather than a frame.

        Returns:
            True only for the workbench entry page in the main frame.
        """
        return is_main_frame and url == QUrl(APP_URL)


class WorkerEvents(QObject):
    """Carry a completed request from the worker back to the GUI thread.

    These signals are internal and are not registered with the renderer channel.
    """

    completed = Signal(object)


class WorkbenchBridge(QObject):
    """Expose the send, copy, and save actions to the installed Vue page.

    A single worker performs transfers. Only the GUI thread updates the bridge's
    request state and opens the system file picker or clipboard.

    Args:
        window: Native parent window for user dialogs and bridge ownership.
    """

    transferFinished = Signal(str)
    interfaceReady = Signal()

    def __init__(self, window: QWidget) -> None:
        """Start with no response and reserve one worker for network requests.

        Qt delivers the worker's completion signal back to the GUI thread.

        Args:
            window: Parent window, which outlives the worker and the bridge.
        """
        super().__init__(window)
        self._window = window
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._events = WorkerEvents(self)
        self._events.completed.connect(
            self._complete_transfer, Qt.ConnectionType.QueuedConnection
        )
        self._cancel = Event()
        self._busy = False
        self._body = b""

    @Slot()
    def confirmInterfaceReady(self) -> None:
        """Notify the window that the installed form has connected.

        Vue calls this slot after rendering the form and finding its native
        actions. The window uses the signal to stop waiting for startup.
        """
        self.interfaceReady.emit()

    @Slot(str, result=bool)
    def startTransfer(self, text: str) -> bool:
        """Accept one request and schedule it without blocking the native window.

        The completion signal contains the result. A second concurrent send is
        declined rather than queued or allowed to overwrite the current response.

        Args:
            text: JSON string containing the `url` and optional `method`, `headers`,
                `body`, `timeout_seconds`, and `follow_redirects` request fields.

        Returns:
            True if scheduled, otherwise false when another transfer is active.
        """
        if self._busy:
            return False
        self._busy = True
        self._body = b""
        self._cancel.clear()
        self._pool.start(lambda: self._execute_transfer(text))
        return True

    def _execute_transfer(self, text: str) -> None:
        """Send the request on the worker and relay the result to Qt.

        An unexpected failure returns a generic message without dumping the
        request or leaving the interface waiting on an unhandled exception.

        Args:
            text: JSON string for execute_request, with a required `url` and
                optional method, headers, body, timeout, and redirect settings.
        """
        try:
            result = execute_request(text, self._cancel)
        except Exception:
            result = {
                "ok": False,
                "error": {
                    "code": "internal_error",
                    "message": "The app could not complete the request.",
                },
            }
        self._events.completed.emit(result)

    @Slot(object)
    def _complete_transfer(self, result: DesktopResult) -> None:
        """Publish one completed result and keep successful bytes ready for saving.

        This slot runs in the GUI thread. A fresh request clears the previous body.

        Args:
            result: A DesktopResult with `ok` and `response` (HTTP status, URL,
                header pairs, base64 bytes and timings) or `ok` and `error`
                (code, message, and optional target details).
        """
        if result["ok"]:
            self._body = b64decode(result["response"]["body_base64"])
        self._busy = False
        self.transferFinished.emit(json.dumps(result, separators=(",", ":")))

    @Slot(str, result=bool)
    def copyText(self, text: str) -> bool:
        """Copy the clicked response's decoded text using the system clipboard.

        The bridge refuses empty or unreasonably large input.

        Args:
            text: Decoded response text up to one character per response byte.

        Returns:
            True after setting the clipboard, or false for invalid input.
        """
        if not self._body or not 0 < len(text) <= MAX_RESPONSE_BODY:
            return False
        QGuiApplication.clipboard().setText(text)
        return True

    @Slot(str, result=str)
    def saveResponse(self, extension: str) -> str:
        """Save the last response bytes to the destination chosen in a native dialog.

        The renderer supplies only a filename extension. The saved bytes stay
        fixed while the picker is open. Qt commits the file only after a full write.

        Args:
            extension: Suggested filename extension, one of `json`, `txt`, or `bin`.

        Returns:
            `saved`, `cancelled`, or `failed`.
        """
        from PySide6.QtCore import QSaveFile

        body = self._body
        if not body or extension not in SAVE_EXTENSIONS:
            return "failed"
        filename, _ = QFileDialog.getSaveFileName(
            self._window, "Save response body", f"response.{extension}"
        )
        if not filename:
            return "cancelled"
        target = QSaveFile(filename)
        if not target.open(QIODevice.OpenModeFlag.WriteOnly):
            return "failed"
        if target.write(body) != len(body):
            target.cancelWriting()
            return "failed"
        return "saved" if target.commit() else "failed"

    def stop_worker(self) -> None:
        """Stop a pending transfer before Qt destroys the window and its signals.

        Libcurl checks the event during its progress callbacks. The window waits
        for that cleanup so it does not leave a worker behind.
        """
        self._cancel.set()
        self._pool.waitForDone()


class WorkbenchWindow(QMainWindow):
    """Open the installed Vue workbench inside the native frame.

    The renderer and its objects live only as long as the window; the Qt profile
    is owned by the application and outlives the page.

    Args:
        profile: A private, off-the-record Qt WebEngine profile for this window.
        assets_dir: Directory with the compiled Vue page and its assets.
        check_startup: Exit after verifying the interface instead of waiting for input.
    """

    def __init__(
        self, profile: QWebEngineProfile, assets_dir: Path, check_startup: bool = False
    ) -> None:
        """Wire the private page and bridge before loading the first document.

        The script and navigation restrictions apply before Vue runs.

        Args:
            profile: Profile used by this app window only.
            assets_dir: Directory containing the built index and scripts.
            check_startup: Exit with a status code rather than show a startup error dialog.

        Raises:
            RuntimeError: If Qt's bundled WebChannel script cannot be loaded.
        """
        super().__init__()
        self.setWindowTitle("GUI Curl")
        self.resize(1190, 820)
        self.setMinimumSize(540, 520)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        profile.installUrlSchemeHandler(b"guicurl", AppResources(assets_dir, profile))
        profile.setUrlRequestInterceptor(AppOnlyRequests(profile))
        self.view = QWebEngineView(self)
        self.setCentralWidget(self.view)
        page = WorkbenchPage(profile, self.view)
        for name in (
            "LocalContentCanAccessRemoteUrls",
            "LocalContentCanAccessFileUrls",
            "JavascriptCanOpenWindows",
            "DnsPrefetchEnabled",
        ):
            attribute = getattr(QWebEngineSettings.WebAttribute, name)
            page.settings().setAttribute(attribute, False)
        self.view.setPage(page)
        self.bridge = WorkbenchBridge(self)
        channel = QWebChannel(page)
        channel.registerObject("workbench", self.bridge)
        page.setWebChannel(channel)
        page.scripts().insert(_load_channel_script())
        self._check_startup = check_startup
        self._startup_pending = True
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(lambda: self._finish_startup(False))
        self.bridge.interfaceReady.connect(lambda: self._finish_startup(True))
        self.view.loadFinished.connect(self._check_page)
        self._startup_timer.start(STARTUP_TIMEOUT_MS)
        self.view.setUrl(QUrl(APP_URL))

    @Slot(bool)
    def _check_page(self, loaded: bool) -> None:
        """Stop waiting early if the entry page failed to load.

        A loaded document still needs to start Vue and connect to the bridge.

        Args:
            loaded: Qt's completion flag for the entry document.
        """
        if not loaded:
            self._finish_startup(False)

    def _finish_startup(self, ready: bool) -> None:
        """Record the first startup result and show errors outside the renderer.

        The native dialog can explain a damaged installation even if Vue does
        not start. The launch check reports the same result as an exit status.

        Args:
            ready: True if the rendered Vue form confirmed its bridge connection.
        """
        if not self._startup_pending:
            return
        self._startup_pending = False
        self._startup_timer.stop()
        if self._check_startup:
            QApplication.exit(0 if ready else 1)
            self.close()
        elif not ready:
            QMessageBox.critical(
                self,
                "GUI Curl",
                "The application interface could not start. Re-extract or rebuild the app folder.",
            )
            self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cancel and join the transfer worker before closing the window.

        No worker may report to Qt after the bridge has been destroyed.

        Args:
            event: Native close notification from Qt.
        """
        self.bridge.stop_worker()
        super().closeEvent(event)


def _load_channel_script() -> QWebEngineScript:
    """Load Qt's bundled channel client before the workbench script runs.

    Qt injects its own installed source in the main document. The app does not
    download or load the channel client as a separate URL.

    Returns:
        A document-creation script for the main frame in Qt's main world.

    Raises:
        RuntimeError: If the Qt WebChannel resource cannot be opened.
    """
    source = QFile(":/qtwebchannel/qwebchannel.js")
    if not source.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("The installed Qt WebChannel script is missing.")
    script = QWebEngineScript()
    script.setName("GUI Curl WebChannel")
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld.value)
    script.setRunsOnSubFrames(False)
    script.setSourceCode(bytes(source.readAll()).decode("utf-8"))
    return script


def launch_workbench() -> int:
    """Open the desktop app and run the native event loop.

    No web server, listening port, or external browser participates in startup.
    An incomplete installation shows a native error dialog instead of a blank window.
    With `--check-startup`, the app closes after the installed form connects or fails.

    Returns:
        The Qt exit status. The startup check exits zero on success and one if
        the installed interface is missing or cannot connect.
    """
    check_startup = sys.argv[1:] == ["--check-startup"]
    if getattr(sys, "frozen", False):
        # The release must not inherit debugging or sandbox changes from other Qt apps.
        for variable in (
            "QTWEBENGINE_REMOTE_DEBUGGING",
            "QTWEBENGINE_CHROMIUM_FLAGS",
            "QTWEBENGINE_DISABLE_SANDBOX",
        ):
            os.environ.pop(variable, None)
    scheme = QWebEngineUrlScheme(b"guicurl")
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(
        QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.CorsEnabled
    )
    QWebEngineUrlScheme.registerScheme(scheme)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("GUI Curl")
    if not (ASSETS_DIR / "index.html").is_file():
        if not check_startup:
            QMessageBox.critical(
                None,
                "GUI Curl",
                "Interface files are missing. Re-extract the release or run npm --prefix web run build from the source checkout.",
            )
        return 1
    try:
        profile = QWebEngineProfile(app)
        window = WorkbenchWindow(profile, ASSETS_DIR, check_startup)
    except RuntimeError as error:
        if not check_startup:
            QMessageBox.critical(None, "GUI Curl", str(error))
        return 1
    window.show()
    return app.exec()
