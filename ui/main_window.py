from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QCheckBox, QComboBox,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from PySide6.QtCore import QEvent, QSettings, QSignalBlocker, QSize, QStandardPaths, Qt, QThreadPool, QTimer
from PySide6.QtGui import QIcon, QPalette, QPixmap
from importlib.util import find_spec
from itertools import count
import os
from tempfile import TemporaryDirectory
from uuid import uuid4
from core.image_loader import VALID_EXTENSIONS
from core.paths import get_resource_path
from core.processor import calculate_default_crop, export_geometry, rotated_image_size
from ui.image_list import ImageList
from ui.camera_roll import CameraRoll
from ui.canvas import Canvas
from ui.inpaint_worker import InpaintWorker
from ui.outpaint_preview_worker import OutpaintPreviewWorker
from core.image_cache import ImageCache

class MainWindow(QMainWindow):
    CUSTOM_ASPECT_LABEL = "Custom..."
    DEFAULT_ASPECT_RATIOS = [
        "1:1", "4:5", "5:4", "2:3", "3:2", "9:16", "16:9", "4:3", "3:4"
    ]

    def __init__(self):
        super().__init__()
        self.setObjectName("mainWindow")
        self.setWindowTitle("QuickCrop")
        self.setWindowIcon(QIcon(get_resource_path("resources/quickcrop_icon.svg")))
        self.resize(1200, 800)
        self.setAcceptDrops(True)

        self.central_widget = QWidget()
        self.central_widget.setObjectName("centralWidget")
        self.setCentralWidget(self.central_widget)
        
        self.main_layout = QVBoxLayout(self.central_widget)
        self.main_layout.setContentsMargins(16, 16, 16, 12)
        self.main_layout.setSpacing(10)
        
        # Settings
        self.settings = QSettings("QuickCrop", "QuickCrop")
        self.output_dir = self.settings.value("output_dir", "")
        
        # State tracking (Toolbar related)
        self.arrange_mode = False
        self.rename_string = self.settings.value("rename_string", "export")
        self.grid_size = int(self.settings.value("grid_size", 6))
        self.rename_enabled = self.settings.value("rename_enabled", False, type=bool)
        self.downsample_enabled = self.settings.value("downsample_enabled", True, type=bool)
        self.res_value = int(self.settings.value("res_value", 1080))
        self.res_mode = self.settings.value("res_mode", "Width")

        self.empty_state = self.create_empty_state()
        self.main_layout.addWidget(self.empty_state, stretch=1)
        self.arrange_toolbar = self.create_arrange_toolbar()
        self.main_layout.addWidget(self.arrange_toolbar)

        self.editor_container = QWidget()
        self.main_layout.addWidget(self.editor_container, stretch=1)
        editor_layout = QHBoxLayout(self.editor_container)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(12)
        editor_layout.addWidget(self.create_image_sidebar())

        self.canvas = Canvas()
        stage_layout = QVBoxLayout()
        stage_layout.setSpacing(8)
        stage_layout.addWidget(self.create_crop_toolbar())
        stage_layout.addWidget(self.create_inpaint_controls())
        self.outpaint_hint = QLabel()
        self.outpaint_hint.setObjectName("secondaryText")
        self.outpaint_hint.setWordWrap(True)
        self.outpaint_hint.hide()
        stage_layout.addWidget(self.outpaint_hint)
        stage_layout.addWidget(self.canvas, stretch=1)
        self.create_image_info_overlay()
        editor_layout.addLayout(stage_layout, stretch=1)

        self.camera_roll = CameraRoll()
        self.main_layout.addWidget(self.camera_roll)

        self.export_toolbar = self.create_export_toolbar()
        self.main_layout.addWidget(self.export_toolbar)

        # Connect signals
        self.image_list.image_selected.connect(self.display_image)
        self.camera_roll.image_selected.connect(self.display_image)
        self.canvas.crop_changed.connect(self._on_crop_changed)
        self.canvas.polygon_changed.connect(self._update_inpaint_controls)
        self.canvas.preview_toggled.connect(self._queue_outpaint_preview)
        self.canvas.navigation_requested.connect(self.navigate)
        self.camera_roll.itemDoubleClicked.connect(self._on_camera_roll_double_clicked)
        self.camera_roll.items_reordered.connect(self._on_items_reordered)
        
        # Debounce timer for thumbnail updates
        self.thumb_update_timer = QTimer()
        self.thumb_update_timer.setSingleShot(True)
        self.thumb_update_timer.timeout.connect(self._refresh_thumbnail)
        
        # State tracking
        self.current_image_path = None
        self.all_paths = []
        self.path_to_index = {} # path -> index
        self.path_to_dims = {}  # path -> (w, h)
        self.duplicates = {}  # entry ID -> (source path, filename)
        self.info_workers = {}  # path -> worker
        self.image_data = {} # path -> {'crop': (nx, ny, nw, nh), 'ratio': str, 'touched': bool}
        self.hidden_paths = set()
        self.inpaint_results = {}
        self.inpaint_directory = None
        self.inpaint_pool = QThreadPool(self)
        self.inpaint_worker = None
        self.inpaint_entry = None
        self.outpaint_preview_worker = None
        self.outpaint_previews = {}
        self.outpaint_visible_state = None
        self.outpaint_preview_error = None
        self.outpaint_timer = QTimer(self)
        self.outpaint_timer.setSingleShot(True)
        self.outpaint_timer.timeout.connect(self._refresh_outpaint_preview)
        self._update_workspace()
        
        # Timer for marking image as touched
        self.touch_timer = QTimer()
        self.touch_timer.setSingleShot(True)
        self.touch_timer.setInterval(1000)
        self.touch_timer.timeout.connect(self._mark_current_as_touched)

        # Navigation buffering
        self._pending_nav_direction = 0
        self._nav_timer = QTimer()
        self._nav_timer.setSingleShot(True)
        self._nav_timer.setInterval(20)  # 20ms window to batch clicks
        self._nav_timer.timeout.connect(self._process_pending_nav)

        self._last_valid_ratio = "4:5"

        # Performance: Image Cache
        self.image_cache = ImageCache()
        self.image_cache.image_ready.connect(self._on_image_cached)
        self.image_cache.load_failed.connect(self._on_image_load_failed)
        
        # Handle file drops before child widgets and keep keyboard shortcuts global.
        QApplication.instance().installEventFilter(self)
        
    @staticmethod
    def _action_button(text, action, tooltip=None):
        button = QPushButton(text)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.clicked.connect(action)
        if tooltip:
            button.setToolTip(tooltip)
        return button

    def create_empty_state(self):
        container = QWidget()
        layout = QVBoxLayout(container)
        drop_zone = QFrame()
        drop_zone.setObjectName("emptyDropZone")
        drop_zone.setMinimumWidth(396)
        content = QVBoxLayout(drop_zone)
        content.setContentsMargins(32, 34, 32, 34)
        content.setSpacing(8)
        center = Qt.AlignmentFlag.AlignHCenter
        title = QLabel("Add images to start")
        title.setObjectName("emptyTitle")
        hint = QLabel("Drop JPEG, PNG, or TIFF files here.")
        hint.setObjectName("secondaryText")
        load = self._action_button("Load Images", self.load_images_dialog)
        load.setProperty("primary", True)

        content.addWidget(title, alignment=center)
        content.addWidget(hint, alignment=center)
        content.addSpacing(8)
        content.addWidget(load, alignment=center)
        layout.addWidget(drop_zone, alignment=Qt.AlignmentFlag.AlignCenter)
        return container

    def create_image_sidebar(self):
        panel = QWidget()
        panel.setObjectName("imageSidebar")
        panel.setFixedWidth(212)
        sidebar = QVBoxLayout(panel)
        sidebar.setContentsMargins(9, 8, 9, 8)
        sidebar.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel("Images")
        title.setObjectName("sectionTitle")
        self.load_btn = self._action_button("Load Images", self.load_images_dialog)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.load_btn)
        sidebar.addLayout(header)

        self.image_list = ImageList()
        self.image_list.setObjectName("imageList")
        sidebar.addWidget(self.image_list, stretch=1)

        self.duplicate_btn = self._action_button(
            "Duplicate", self.duplicate_current_image, "Create another crop from this image"
        )
        self.skip_btn = self._action_button("Skip", self._toggle_skip_current, "Skip or include this image in export (I)")
        self.remove_btn = self._action_button("Remove", self._remove_current, "Remove this image from the batch (Backspace)")
        self.clear_btn = self._action_button("Clear Images", self.clear_images)
        self.remove_btn.setProperty("quiet", True)
        self.clear_btn.setProperty("quiet", True)
        for buttons in ((self.duplicate_btn, self.skip_btn), (self.remove_btn, self.clear_btn)):
            row = QHBoxLayout()
            row.setSpacing(6)
            for button in buttons:
                row.addWidget(button, stretch=1)
            sidebar.addLayout(row)
        return panel

    def create_crop_toolbar(self):
        container = QWidget()
        container.setObjectName("cropToolbar")
        layout = QHBoxLayout(container)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self.tool_combo = QComboBox()
        self.tool_combo.setAccessibleName("Editing tool")
        for label, tool in (("Crop", "crop"), ("Inpaint Crop", "outpaint"), ("Polygon Inpaint", "polygon")):
            self.tool_combo.addItem(label, tool)
        self.tool_combo.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.tool_combo.currentIndexChanged.connect(self._select_editor_tool)
        layout.addWidget(self.tool_combo)
        layout.addSpacing(4)

        ratio_label = QLabel("Ratio")
        self.aspect_combo = QComboBox()
        self.aspect_combo.addItems(self.DEFAULT_ASPECT_RATIOS + [self.CUSTOM_ASPECT_LABEL])
        self.aspect_combo.setCurrentText("4:5")
        self.aspect_combo.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.aspect_combo.currentTextChanged.connect(self._on_aspect_combo_changed)
        ratio_label.setBuddy(self.aspect_combo)
        layout.addWidget(ratio_label)
        layout.addWidget(self.aspect_combo)
        layout.addSpacing(8)

        self.transform_tools = QWidget()
        tools = QHBoxLayout(self.transform_tools)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(4)
        for icon, label, action in (
            ("rotate_ccw", "Rotate 90° counterclockwise", lambda: self.canvas.rotate_image(-90, snap_to_largest=True)),
            ("rotate_cw", "Rotate 90° clockwise", lambda: self.canvas.rotate_image(90, snap_to_largest=True)),
        ):
            button = self._action_button("", action, label)
            button.setAccessibleName(label)
            button.setProperty("tool", True)
            button.setIcon(QIcon(get_resource_path(f"resources/{icon}.svg")))
            button.setIconSize(QSize(18, 18))
            tools.addWidget(button)

        transform = QPushButton("Transform")
        transform.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        menu = QMenu(transform)
        for icon, label, action in (
            ("rotate_180", "Rotate 180°", lambda: self.canvas.rotate_image(180, snap_to_largest=True)),
            ("mirror_h", "Flip horizontally", lambda: self.canvas.mirror_image(True, False)),
            ("mirror_v", "Flip vertically", lambda: self.canvas.mirror_image(False, True)),
        ):
            menu.addAction(QIcon(get_resource_path(f"resources/{icon}.svg")), label).triggered.connect(action)
        menu.addSeparator()
        menu.addAction("Reset crop and transforms").triggered.connect(self.reset_current_image)
        transform.setMenu(menu)
        tools.addWidget(transform)
        layout.addWidget(self.transform_tools)
        layout.addStretch()

        self.info_btn = self._action_button(
            "Info", self._update_image_info, "Show input dimensions, output dimensions, and scale factor"
        )
        self.info_btn.setCheckable(True)
        self.info_btn.setProperty("quiet", True)
        layout.addWidget(self.info_btn)

        self.preview_btn = self._action_button("Preview", self.canvas.toggle_preview, "Toggle crop preview (Space)")
        self.preview_btn.setCheckable(True)
        self.preview_btn.setChecked(self.canvas.preview_mode)
        self.canvas.preview_toggled.connect(self.preview_btn.setChecked)
        layout.addWidget(self.preview_btn)
        return container

    def create_image_info_overlay(self):
        viewport = self.canvas.viewport()
        self.image_info = QFrame(viewport)
        self.image_info.setObjectName("imageInfo")
        self.image_info.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        rows = QGridLayout(self.image_info)
        rows.setContentsMargins(10, 8, 10, 8)
        rows.setHorizontalSpacing(14)
        rows.setVerticalSpacing(4)
        self.input_size_label = QLabel()
        self.output_size_label = QLabel()
        self.scale_factor_label = QLabel()
        self.scale_factor_label.setAccessibleDescription("Crop pixels per output pixel along the selected resize dimension")
        for index, (name, value) in enumerate((
            ("Input", self.input_size_label),
            ("Output", self.output_size_label),
            ("Scale factor", self.scale_factor_label),
        )):
            label = QLabel(name)
            label.setObjectName("secondaryText")
            value.setAlignment(Qt.AlignmentFlag.AlignRight)
            rows.addWidget(label, index, 0)
            rows.addWidget(value, index, 1)

        self.canvas_status = QLabel()
        self.canvas_status.setObjectName("canvasStatus")
        self.canvas_status.hide()
        overlay = QGridLayout(viewport)
        overlay.setContentsMargins(12, 12, 12, 12)
        overlay.addWidget(self.image_info, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        overlay.addWidget(self.canvas_status, 0, 0, Qt.AlignmentFlag.AlignCenter)
        self.image_info.hide()

    def _update_image_info(self):
        entry = self.current_image_path
        if not self.info_btn.isChecked() or entry is None or self.canvas.pixmap_item is None:
            self.image_info.hide()
            return

        source_size = self.path_to_dims.get(self._source_path(entry))
        if source_size is None:
            image, full_quality = self.image_cache.get_image(self._source_path(entry))
            if full_quality:
                source_size = (image.width(), image.height())

        self.input_size_label.setText("—" if source_size is None else f"{source_size[0]} × {source_size[1]} px")
        output_text = scale_text = "—"
        if source_size is not None:
            rotation, _, _ = self.canvas.get_transform_state()
            mode = self.res_mode_combo.currentText()
            try:
                (left, top, right, bottom), (width, height) = export_geometry(
                    rotated_image_size(source_size, rotation),
                    self.canvas.get_normalized_crop_rect(),
                    self.downsample_btn.isChecked(),
                    self.res_spin.value(),
                    mode,
                    allow_outside=self.canvas.outpaint_mode,
                )
            except ValueError:
                pass
            else:
                output_text = f"{width} × {height} px"
                scale = (right - left) / width if mode == "Width" else (bottom - top) / height
                scale_text = f"{scale:.4f}".rstrip("0").rstrip(".") + "×"
                if scale < 1:
                    scale_text = f"<b>{scale_text} · Upscaled</b>"
        self.output_size_label.setText(output_text)
        self.scale_factor_label.setText(scale_text)
        self.image_info.show()

    def create_inpaint_controls(self):
        self.inpaint_controls = QWidget()
        self.inpaint_controls.setObjectName("inpaintToolbar")
        row = QHBoxLayout(self.inpaint_controls)
        row.setContentsMargins(8, 5, 8, 5)
        row.setSpacing(8)
        self.inpaint_hint = QLabel()
        self.inpaint_hint.setObjectName("secondaryText")
        self.inpaint_hint.setWordWrap(True)
        row.addWidget(self.inpaint_hint, stretch=1)
        self.inpaint_method = QComboBox()
        self.inpaint_method.setAccessibleName("Inpainting method")
        self.inpaint_method.addItems(["OpenCV", "LaMa"])
        self.inpaint_method.setCurrentIndex(int(self.settings.value("inpaint_lama", False, type=bool)))
        self.inpaint_method.setToolTip("Use LaMa to fill larger selections from the surrounding image.")
        self.inpaint_method.currentIndexChanged.connect(
            lambda index: self.settings.setValue("inpaint_lama", bool(index))
        )
        self.inpaint_method.currentIndexChanged.connect(self._update_inpaint_controls)
        row.addWidget(self.inpaint_method)
        self.inpaint_mode = QComboBox()
        self.inpaint_mode.setAccessibleName("Inpainting quality")
        self.inpaint_mode.addItems(["Fast preview", "Full size"])
        self.inpaint_mode.setCurrentIndex(int(self.settings.value("inpaint_full_size", False, type=bool)))
        self.inpaint_mode.setToolTip("Fast preview defers applying the fill to the full image until export.")
        self.inpaint_mode.currentIndexChanged.connect(
            lambda index: self.settings.setValue("inpaint_full_size", bool(index))
        )
        self.inpaint_mode.currentIndexChanged.connect(self._update_inpaint_controls)
        row.addWidget(self.inpaint_mode)
        self.inpaint_btn = self._action_button("Inpaint", self._inpaint_selection)
        self.inpaint_btn.setProperty("primary", True)
        row.addWidget(self.inpaint_btn)
        return self.inpaint_controls

    def _select_editor_tool(self):
        tool = self.tool_combo.currentData()
        if tool == "polygon":
            self.canvas.set_polygon_mode(True)
        else:
            self.canvas.set_polygon_mode(False)
            extend = tool == "outpaint"
            if self.canvas.outpaint_mode != extend:
                needs_fill = self.canvas.outpaint_needs_fill()
                if self.canvas.preview_mode:
                    self.canvas.toggle_preview()
                self.canvas.outpaint_mode = extend
                if needs_fill and not extend:
                    self.canvas.reset_crop_rect()
                self.canvas.update_fitting()
                self.save_current_state()
        self._update_workspace()
        self.canvas.setFocus()

    def _queue_outpaint_preview(self):
        self.outpaint_timer.start(0)

    def _outpaint_model(self):
        path = self._configured_lama_model()
        return path if os.path.isfile(path) and find_spec("onnxruntime") else None

    def _outpaint_geometry(self):
        return (self._render_path(self.current_image_path), self.canvas.get_normalized_crop_rect(),
                self.canvas.get_transform_state())

    def _refresh_outpaint_preview(self):
        canvas = self.canvas
        entry = self.current_image_path
        show_hint = bool(entry and canvas.pixmap_item and canvas.outpaint_mode and not self.arrange_mode
                         and not canvas.polygon_mode)
        self.outpaint_hint.setVisible(show_hint)
        if not show_hint:
            return
        if not canvas.preview_mode:
            self.outpaint_preview_error = None
            self.outpaint_hint.setText("Drag the crop beyond the image. Preview shows the fill.")
            return
        if not canvas.outpaint_needs_fill():
            self.outpaint_hint.setText("Crop is inside the image.")
            return

        model_path = self._outpaint_model()
        state = (*self._outpaint_geometry(), model_path)
        if self.outpaint_visible_state == (entry, state):
            self.outpaint_hint.setText("The previewed fill will be reused on export.")
            return

        if canvas.outpaint_preview is not None:
            canvas.outpaint_preview = None
            self.outpaint_visible_state = None
            canvas.viewport().update()
        if self.outpaint_preview_error and self.outpaint_preview_error[:2] == (entry, state):
            self.outpaint_hint.setText(self.outpaint_preview_error[2])
            return

        self.outpaint_hint.setText(f"Extending crop with {'LaMa' if model_path else 'OpenCV'}…")
        image, _ = self.image_cache.get_image(state[0])
        if image is None or self.outpaint_preview_worker is not None:
            return
        previous = self.outpaint_previews.get(entry)
        fill = previous[1] if previous and previous[0] == state else None
        worker = OutpaintPreviewWorker(entry, state, image, fill)
        self.outpaint_preview_worker = worker
        worker.signals.finished.connect(self._on_outpaint_preview)
        worker.signals.failed.connect(self._on_outpaint_preview_failed)
        self.inpaint_pool.start(worker)

    def _on_outpaint_preview(self, image, fill):
        worker = self.outpaint_preview_worker
        self.outpaint_preview_worker = None
        if worker.entry in self.path_to_index:
            self.outpaint_previews[worker.entry] = worker.state, fill
        if (worker.entry is not None and worker.entry == self.current_image_path and self.canvas.outpaint_mode
                and worker.state[:3] == self._outpaint_geometry()):
            self.canvas.outpaint_preview = QPixmap.fromImage(image)
            self.outpaint_visible_state = worker.entry, worker.state
            self.canvas.viewport().update()
        self._refresh_outpaint_preview()

    def _on_outpaint_preview_failed(self, error):
        worker = self.outpaint_preview_worker
        self.outpaint_preview_worker = None
        self.outpaint_preview_error = worker.entry, worker.state, error
        self._refresh_outpaint_preview()

    def _update_inpaint_controls(self):
        busy = self.inpaint_worker is not None
        tool = "polygon" if self.canvas.polygon_mode else "outpaint" if self.canvas.outpaint_mode else "crop"
        with QSignalBlocker(self.tool_combo):
            self.tool_combo.setCurrentIndex(self.tool_combo.findData(tool))
        self.tool_combo.setEnabled(self.canvas.pixmap_item is not None and not busy)
        self.inpaint_controls.setVisible(self.canvas.polygon_mode or busy)
        self.inpaint_method.setEnabled(not busy)
        self.inpaint_mode.setEnabled(not busy)
        self.inpaint_btn.setEnabled(self.canvas.polygon_closed and not busy)
        if busy:
            if self.inpaint_worker.model_path:
                hint = "Generating LaMa fill…"
            else:
                hint = "Preparing inpaint preview…" if self.inpaint_worker.fast_preview else "Inpainting at full resolution…"
        elif self.canvas.polygon_closed:
            if self.inpaint_method.currentIndex() and self.inpaint_mode.currentIndex() == 0:
                hint = "The generated preview fill will be reused on export."
            else:
                hint = ("Full-resolution fill runs during export." if self.inpaint_mode.currentIndex() == 0
                        else "The fill is applied to the full image now.")
        else:
            hint = "Click to place points. Click the first point or press Enter to finish."
        self.inpaint_hint.setText(hint)
        self._queue_outpaint_preview()

    def _configured_lama_model(self):
        data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
        default = os.path.join(data_dir, "QuickCrop", "models", "lama_512_int8.onnx")
        return self.settings.value("lama_model_path", default)

    def _lama_model_path(self):
        path = self._configured_lama_model()
        if os.path.isfile(path):
            return path
        path, _ = QFileDialog.getOpenFileName(self, "Select the LaMa model (lama_512_int8.onnx)", "", "ONNX model (*.onnx)")
        if path:
            self.settings.setValue("lama_model_path", path)
        return path

    def _inpaint_selection(self):
        if not self.canvas.polygon_closed or self.inpaint_worker is not None:
            return
        model_path = None
        if self.inpaint_method.currentIndex():
            model_path = self._lama_model_path()
            if not model_path:
                return
        entry = self.current_image_path
        try:
            if self.inpaint_directory is None:
                self.inpaint_directory = TemporaryDirectory(prefix="quickcrop-inpaint-", ignore_cleanup_errors=True)
        except OSError as error:
            QMessageBox.warning(self, "Inpainting Failed", str(error))
            return
        destination = os.path.join(self.inpaint_directory.name, f"{uuid4().hex}.tif")
        fast_preview = self.inpaint_mode.currentIndex() == 0
        preview, _ = self.image_cache.get_image(self._render_path(entry))
        worker = InpaintWorker(
            self._source_path(entry), self.inpaint_results.get(entry), tuple(self.canvas.polygon_points),
            destination, fast_preview, preview if fast_preview else None, model_path,
        )
        self.inpaint_worker = worker
        self.inpaint_entry = entry
        worker.signals.finished.connect(self._on_inpaint_finished)
        worker.signals.failed.connect(self._on_inpaint_failed)
        self._update_workspace()
        self.canvas.setFocus()
        self.inpaint_pool.start(worker)

    def _on_inpaint_finished(self, result):
        entry = self.inpaint_entry
        self.inpaint_worker = None
        self.inpaint_entry = None
        self.canvas.set_polygon_mode(False)
        if entry is not None:
            self.inpaint_results[entry] = result
            self.camera_roll.set_source_path(entry, result.display_path)
            self.image_cache.update_window(
                self.path_to_index[self.current_image_path],
                [self._render_path(path) for path in self.all_paths],
            )
        self._update_workspace()

    def _on_inpaint_failed(self, message):
        entry = self.inpaint_entry
        self.inpaint_worker = None
        self.inpaint_entry = None
        self._update_workspace()
        if entry is not None:
            QMessageBox.warning(self, "Inpainting Failed", message)

    def closeEvent(self, event):
        self.inpaint_pool.waitForDone()
        super().closeEvent(event)

    def create_arrange_toolbar(self):
        container = QWidget()
        container.setObjectName("arrangeToolbar")
        layout = QHBoxLayout(container)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(8)
        back = self._action_button("Back to Crop", lambda: self.toggle_arrange_mode(False))
        hint = QLabel("Drag images to reorder")
        hint.setObjectName("secondaryText")
        layout.addWidget(back)
        layout.addWidget(hint)
        layout.addStretch()

        columns = QLabel("Columns")
        self.grid_size_spin = QSpinBox()
        self.grid_size_spin.setRange(1, 12)
        self.grid_size_spin.setValue(self.grid_size)
        self.grid_size_spin.valueChanged.connect(self._on_grid_size_changed)
        columns.setBuddy(self.grid_size_spin)
        layout.addWidget(columns)
        layout.addWidget(self.grid_size_spin)
        layout.addSpacing(8)

        self.rename_btn = QCheckBox("Rename")
        self.rename_btn.setChecked(self.rename_enabled)
        self.rename_btn.toggled.connect(self._on_rename_toggled)
        layout.addWidget(self.rename_btn)

        self.rename_input = QLineEdit(self.rename_string)
        self.rename_input.setAccessibleName("Filename prefix")
        self.rename_input.setPlaceholderText("Filename prefix")
        self.rename_input.setFixedWidth(132)
        self.rename_input.setEnabled(self.rename_enabled)
        self.rename_input.textChanged.connect(self._on_rename_string_changed)
        layout.addWidget(self.rename_input)
        return container

    def create_export_toolbar(self):
        container = QWidget()
        container.setObjectName("exportToolbar")
        layout = QHBoxLayout(container)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(7)

        self.downsample_btn = QCheckBox("Downsample")
        self.downsample_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.downsample_btn.setChecked(self.downsample_enabled)
        self.downsample_btn.toggled.connect(self._on_downsample_toggled)
        layout.addWidget(self.downsample_btn)

        self.res_mode_combo = QComboBox()
        self.res_mode_combo.setAccessibleName("Resize dimension")
        self.res_mode_combo.addItems(["Width", "Height"])
        self.res_mode_combo.setCurrentText(self.res_mode)
        self.res_mode_combo.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.res_mode_combo.setEnabled(self.downsample_enabled)
        self.res_mode_combo.currentTextChanged.connect(lambda t: self.settings.setValue("res_mode", t))
        self.res_mode_combo.currentTextChanged.connect(self._update_image_info)
        layout.addWidget(self.res_mode_combo)

        self.res_spin = QSpinBox()
        self.res_spin.setAccessibleName("Target size in pixels")
        self.res_spin.setRange(100, 10000)
        self.res_spin.setSuffix(" px")
        self.res_spin.setValue(self.res_value)
        self.res_spin.setEnabled(self.downsample_enabled)
        self.res_spin.valueChanged.connect(lambda v: self.settings.setValue("res_value", v))
        self.res_spin.valueChanged.connect(self._update_image_info)
        layout.addWidget(self.res_spin)
        layout.addStretch()

        self.out_btn = self._action_button("Output Folder", self.set_output_folder)
        self._update_output_folder_button()
        layout.addWidget(self.out_btn)

        self.arrange_btn = self._action_button("Arrange", lambda: self.toggle_arrange_mode(True))
        layout.addWidget(self.arrange_btn)

        self.export_new_btn = self._action_button(
            "Export as New", lambda: self.export_images(save_as_new=True),
            "Keep existing output files and add a numbered suffix when needed",
        )
        layout.addWidget(self.export_new_btn)
        self.export_btn = self._action_button(
            "Export", self.export_images, "Export using the current names and replace matching output files"
        )
        self.export_btn.setProperty("primary", True)
        layout.addWidget(self.export_btn)
        return container

    def load_images_dialog(self):
        last_dir = self.settings.value("last_input_dir", "")
        patterns = " ".join(f"*{extension}" for extension in VALID_EXTENSIONS)
        files, _ = QFileDialog.getOpenFileNames(self, "Select Images", last_dir, f"Images ({patterns})")
        if files:
            self.settings.setValue("last_input_dir", os.path.dirname(files[0]))
            self.load_images_list(files)

    def _handle_image_drop(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if not paths:
            return False

        images = [path for path in paths if path.lower().endswith(VALID_EXTENSIONS)]
        if event.type() == QEvent.Type.Drop:
            images = [path for path in images if os.path.isfile(path)]

        if images and event.possibleActions() & Qt.DropAction.CopyAction:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            if event.type() == QEvent.Type.Drop:
                self.load_images_list(images)
        else:
            event.ignore()
        return True

    def set_output_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Output Folder", self.output_dir)
        if folder:
            self.output_dir = folder
            self.settings.setValue("output_dir", folder)
            self._update_output_folder_button()

    def _update_output_folder_button(self):
        if self.output_dir:
            path = os.path.normpath(self.output_dir)
            name = os.path.basename(path) or path
            label = self.out_btn.fontMetrics().elidedText(f"To {name}", Qt.TextElideMode.ElideRight, 120)
            self.out_btn.setText(label)
            self.out_btn.setToolTip(path)
            self.out_btn.setAccessibleName(f"Change output folder from {path}")
        else:
            self.out_btn.setText("Output Folder")
            self.out_btn.setToolTip("Choose where to save exported images")

    def load_images_list(self, images):
        from ui.image_info_loader import ImageInfoLoader
        
        # Don't reset state if we have existing images
        if not self.all_paths:
             self.image_data = {}
             self.current_image_path = None

        # Determine which images are actually new
        new_images = [img for img in dict.fromkeys(images) if img not in self.path_to_index]
        if not new_images:
            return

        for img_path in new_images:
            filename = os.path.basename(img_path)
            self.path_to_index[img_path] = len(self.all_paths)
            self.all_paths.append(img_path)
            self.image_list.add_image(filename, img_path)
            self.camera_roll.add_image(filename, img_path, defer_thumbnail=True)

            info_worker = ImageInfoLoader(img_path)
            self.info_workers[img_path] = info_worker
            info_worker.signals.finished.connect(self._on_image_info_loaded)
            info_worker.signals.error.connect(self._on_image_info_failed)
            self.camera_roll.thread_pool.start(info_worker)
            
        # Display the first of the newly added images if nothing is selected
        if not self.current_image_path:
            self.display_image(new_images[0])
        self._update_workspace()

    def _on_image_info_loaded(self, path, w, h):
        worker = self.info_workers.get(path)
        if worker is None or self.sender() is not worker.signals:
            return
        del self.info_workers[path]

        self.path_to_dims[path] = (w, h)
        if self.current_image_path and path == self._source_path(self.current_image_path):
            self._update_image_info()

        if path == self.current_image_path and self.canvas.pixmap_item is not None:
            self.save_current_state()
            return

        data = self.image_data.setdefault(path, {})
        if 'crop' in data:
            return

        ratio_str = data.get('ratio', self._get_active_ratio())
        default_crop = calculate_default_crop(w, h, ratio_str)
        data.update(crop=default_crop, ratio=ratio_str, touched=True)
        self.camera_roll.update_thumbnail(path, default_crop)

    def _on_image_info_failed(self, path, _message):
        worker = self.info_workers.get(path)
        if worker is not None and self.sender() is worker.signals:
            del self.info_workers[path]
            self.camera_roll.update_thumbnail(path)

    def _source_path(self, entry):
        return self.duplicates[entry][0] if entry in self.duplicates else entry

    def _render_path(self, entry):
        result = self.inpaint_results.get(entry)
        return result.display_path if result else self._source_path(entry)

    def _entry_filename(self, entry):
        return self.duplicates[entry][1] if entry in self.duplicates else os.path.basename(entry)

    def duplicate_current_image(self):
        current = self.current_image_path
        if current is None or self.canvas.pixmap_item is None:
            return

        self.save_current_state()
        source = self._source_path(current)
        stem, extension = os.path.splitext(os.path.basename(source))
        existing_names = {self._entry_filename(entry).casefold() for entry in self.all_paths}
        number = 2
        while f"{stem}_{number}{extension}".casefold() in existing_names:
            number += 1
        filename = f"{stem}_{number}{extension}"

        entry = uuid4().hex
        index = self.path_to_index[current] + 1
        self.duplicates[entry] = (source, filename)
        data = self.image_data[current].copy()
        self.image_data[entry] = data
        self.all_paths.insert(index, entry)
        self.path_to_index = {path: i for i, path in enumerate(self.all_paths)}
        self.image_list.add_image(filename, entry, index)
        self.camera_roll.add_image(filename, entry, source_path=source, index=index,
                                   crop_rect=data['crop'], rotation=data['rotation'],
                                   flip_h=data['flip_h'], flip_v=data['flip_v'], outpaint=data.get('outpaint', False))
        self.display_image(entry)
        if self.canvas.preview_mode:
            self.canvas.toggle_preview()

    def save_current_state(self):
        if self.current_image_path and self.canvas.pixmap_item is not None:
            norm_rect = self.canvas.get_normalized_crop_rect()
            ratio = self._get_active_ratio()
            touched = self.image_data.get(self.current_image_path, {}).get('touched', False)
            
            rot, fh, fv = self.canvas.get_transform_state()
            
            self.image_data[self.current_image_path] = {
                'crop': norm_rect,
                'ratio': ratio,
                'touched': touched,
                'rotation': rot,
                'flip_h': fh,
                'flip_v': fv,
                'outpaint': self.canvas.outpaint_mode,
            }

    def display_image(self, path):
        if self.current_image_path == path:
            return
        self.canvas.set_polygon_mode(False)
        target_preview_mode = self.canvas.preview_mode
            
        # Save previous
        self.save_current_state()
        if self.thumb_update_timer.isActive():
            self.thumb_update_timer.stop()
            self._refresh_thumbnail()
        
        self.current_image_path = path
        self.canvas.outpaint_mode = self.image_data.get(path, {}).get('outpaint', False)
        self.canvas.outpaint_preview = None
        self.outpaint_visible_state = None

        # Sync selection in lists
        self.sync_selection(path)
        
        # Try Cache
        cached_image, _ = self.image_cache.get_image(self._render_path(path))
        
        if cached_image:
            pixmap = QPixmap.fromImage(cached_image)
            self.canvas.load_image(pixmap)
        else:
            # NO synchronous fallback. Clear canvas and wait for cache signal.
            self.canvas.clear()
        
        # Update Cache Window
        self.image_cache.update_window(self.path_to_index[path],
                                       [self._render_path(entry) for entry in self.all_paths])
            
        # Restore state or default
        if path in self.image_data:
            data = self.image_data[path]
            ratio = data.get('ratio', "4:5")
            
            # Block signals to prevent triggering update_aspect_ratio (global override) 
            # while we are just switching images
            self._ensure_ratio_in_combo(ratio)
            self.aspect_combo.blockSignals(True)
            self.aspect_combo.setCurrentText(ratio)
            self.aspect_combo.blockSignals(False)
            self._last_valid_ratio = ratio
            
            # Force update canvas ratio immediately before restoring rect
            self.canvas.set_aspect_ratio(ratio)
            
            # Restore Transform
            rot = data.get('rotation', 0)
            fh = data.get('flip_h', False)
            fv = data.get('flip_v', False)
            self.canvas.set_transform_state(rot, fh, fv)
            
            if 'crop' in data:
                self.canvas.restore_crop_rect(data['crop'])
        else:
            # Default: just set aspect ratio, canvas center it by default
            try:
                current_ratio = self._get_active_ratio()
            except (AttributeError, RuntimeError):
                current_ratio = "4:5"
                
            self.canvas.set_aspect_ratio(current_ratio)
            # Initialize image data WITHOUT a crop rect yet - let canvas set default
            self.image_data[path] = {
                'touched': False, 
                'ratio': current_ratio
            }
            
        # Refresh thumbnail based on touched state
        if self.image_data[path].get('touched', False):
            self._refresh_thumbnail()
        elif path not in self.info_workers:
            data = self.image_data.get(path, {})
            rot = data.get('rotation', 0)
            fh = data.get('flip_h', False)
            fv = data.get('flip_v', False)
            self.camera_roll.update_thumbnail(path, rotation=rot, flip_h=fh, flip_v=fv)

        # Start timer to mark as touched
        if not self.image_data[path].get('touched', False):
            self.touch_timer.start()

        # Preserve whichever mode (preview or edit) was active before switching
        if self.canvas.preview_mode != target_preview_mode:
            self.canvas.toggle_preview()

        self._update_workspace()

    def update_aspect_ratio(self, text):
        self.canvas.set_aspect_ratio(text)

        linked_entries = self.duplicates.keys() | {source for source, _ in self.duplicates.values()}
        if self.current_image_path in linked_entries:
            paths = [self.current_image_path]
        else:
            paths = [path for path in self.all_paths if path not in linked_entries]
            self.camera_roll.set_aspect_ratio(text)

        for path in paths:
            dimensions = self.path_to_dims.get(self._source_path(path))
            if path == self.current_image_path and self.canvas.pixmap_item is not None:
                self.save_current_state()
                self._refresh_thumbnail()
                continue

            data = self.image_data.setdefault(path, {})
            data['ratio'] = text
            if dimensions:
                w, h = dimensions
                # Account for rotation when calculating default crop
                rot = data.get('rotation', 0)
                fh = data.get('flip_h', False)
                fv = data.get('flip_v', False)
                
                # Visible dimensions after rotation (90, 270 deg swaps dims)
                calc_w, calc_h = w, h
                if rot % 180 != 0:
                    calc_w, calc_h = h, w
                    
                new_crop = calculate_default_crop(calc_w, calc_h, text)
                data['crop'] = new_crop
                self.camera_roll.update_thumbnail(path, new_crop, rot, fh, fv, data.get('outpaint', False))
        
    def eventFilter(self, watched, event):
        if (
            event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
            and isinstance(watched, QWidget)
            and watched.window() is self
            and self._handle_image_drop(event)
        ):
            return True

        if (
            event.type() == QEvent.Type.KeyPress
            and not self.arrange_mode
            and isinstance(watched, QWidget)
            and watched.window() is self
            and not isinstance(watched, (QComboBox, QAbstractSpinBox, QLineEdit))
        ):
            if self.canvas.polygon_mode:
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if not self.canvas.polygon_closed:
                        self.canvas.close_polygon()
                        return True
                elif event.key() == Qt.Key.Key_Escape:
                    self.canvas.set_polygon_mode(False)
                    return True
                elif event.key() == Qt.Key.Key_Backspace:
                    self.canvas.remove_polygon_point()
                    return True
            if event.key() == Qt.Key.Key_Space and isinstance(watched, QAbstractButton):
                return False
            if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_J, Qt.Key.Key_K):
                # Navigate image list
                direction = 1
                if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_J):
                    direction = -1
                
                self.navigate(direction)
                return True # Stop event here
            
            elif event.key() in (Qt.Key.Key_Up, Qt.Key.Key_I):
                self._toggle_skip_current()
                return True
            
            elif event.key() in (Qt.Key.Key_O, Qt.Key.Key_Backspace):
                self._remove_current()
                return True
            
            elif event.key() == Qt.Key.Key_L:
                self.canvas.reset_crop_rect()
                self.canvas.viewport().update()
                self._on_crop_changed()
                return True
            
            elif event.key() == Qt.Key.Key_Space:
                self.canvas.toggle_preview()
                return True
                
        return super().eventFilter(watched, event)

    def navigate(self, direction):
        """Buffer navigation requests to handle rapid clicks."""
        self._pending_nav_direction += direction
        self._nav_timer.start()

    def _process_pending_nav(self):
        """Apply aggregated navigation requests."""
        direction = self._pending_nav_direction
        self._pending_nav_direction = 0
        
        if direction == 0:
            return

        current_row = self.image_list.currentRow()
        if current_row == -1:
            if self.image_list.count() > 0:
                current_row = 0
            else:
                return

        # Find target row by stepping one by one to handle skips correctly
        target_row = current_row
        steps_to_take = abs(direction)
        step = 1 if direction > 0 else -1
        count = self.image_list.count()
        
        # Avoid infinite loop if all images are hidden or only one remains
        non_hidden_count = count - len(self.hidden_paths)
        if non_hidden_count <= 0:
            return

        # Cap steps to take to avoid multiple unnecessary loops
        # (Though with 20ms buffer it's unlikely to be huge)
        steps_to_take %= non_hidden_count
        if steps_to_take == 0 and abs(direction) > 0:
            # If we navigated exactly one full circle of visible images, just stay here.
            # But usually we at least want to move if it's a single click.
            if abs(direction) < non_hidden_count:
                steps_to_take = abs(direction)
            else:
                return

        while steps_to_take > 0:
            target_row = (target_row + step) % count
            # If this image is skipped, we don't count it as a "step"
            path = self.image_list.item(target_row).data(100)
            if path not in self.hidden_paths:
                steps_to_take -= 1
        
        if target_row != current_row:
            self.image_list.setCurrentRow(target_row)
            item = self.image_list.item(target_row)
            path = item.data(100)
            self.display_image(path)

    def export_images(self, *, save_as_new=False):
        entries = [entry for entry in self.all_paths if entry not in self.hidden_paths]
        if not entries or self.inpaint_worker is not None:
            return
        self.save_current_state()

        rename = self.arrange_mode and self.rename_enabled
        if rename and (os.path.splitdrive(self.rename_string)[0]
                       or os.path.basename(self.rename_string) != self.rename_string):
            QMessageBox.warning(self, "Invalid filename prefix", "Enter a filename prefix without a folder path.")
            return

        if not self.output_dir:
            self.set_output_folder()
            if not self.output_dir:
                return
        output_dir = self.output_dir
        try:
            os.makedirs(output_dir, exist_ok=True)
        except OSError as error:
            QMessageBox.critical(self, "Could not open output folder", f"{output_dir}\n{error.strerror or error}")
            return

        from ui.processing_dialog import ProcessingDialog

        dialog = ProcessingDialog(self)
        dialog.start_processing(
            self._export_tasks(entries, output_dir, rename),
            output_dir,
            downsample=self.downsample_btn.isChecked(),
            target_res=self.res_spin.value(),
            res_mode=self.res_mode_combo.currentText(),
            save_as_new=save_as_new,
        )
        dialog.exec()

    def _export_tasks(self, entries, output_dir, rename):
        tasks = []
        used_names = set()
        entry_names = {self._entry_filename(entry).casefold() for entry in self.all_paths}
        source_paths = {os.path.realpath(self._source_path(entry)).casefold() for entry in self.all_paths}
        default_ratio = "4:5" if self.arrange_mode else self._get_active_ratio()
        for index, entry in enumerate(entries, start=1):
            stem, extension = os.path.splitext(self._entry_filename(entry))
            if rename:
                stem = f"{self.rename_string}_{index:02}"
            for suffix in count(1):
                filename = f"{stem}{extension}" if suffix == 1 else f"{stem}_{suffix}{extension}"
                key = filename.casefold()
                if key in used_names or (suffix > 1 and key in entry_names):
                    continue
                output_path = os.path.join(output_dir, filename)
                if os.path.realpath(output_path).casefold() not in source_paths:
                    break
            used_names.add(key)

            data = self.image_data.get(entry, {})
            crop = data.get("crop")
            rotation = data.get("rotation", 0)
            flip_h = data.get("flip_h", False)
            flip_v = data.get("flip_v", False)
            inpaint = self.inpaint_results.get(entry)
            outpaint = data.get("outpaint", False)
            model_path = self._outpaint_model() if outpaint else None
            previous = self.outpaint_previews.get(entry)
            state = (self._render_path(entry), crop, (rotation, flip_h, flip_v), model_path)
            fill = previous[1] if previous and previous[0] == state else None

            tasks.append({
                "source_path": self._source_path(entry),
                "retouched_path": inpaint.full_path if inpaint else None,
                "inpaint_polygons": inpaint.pending_polygons if inpaint else (),
                "normalized_crop": crop,
                "aspect_ratio": data.get("ratio", default_ratio),
                "output_path": output_path,
                "rotation": rotation,
                "flip_h": flip_h,
                "flip_v": flip_v,
                "outpaint": outpaint,
                "outpaint_model": model_path,
                "outpaint_fill": fill,
            })
        return tasks

    def clear_images(self):
        self.image_list.clear()
        self.camera_roll.clear()
        self.image_cache.clear()
        self.image_data = {}
        self.current_image_path = None
        self.all_paths = []
        self.path_to_index = {}
        self.path_to_dims.clear()
        self.info_workers.clear()
        self.duplicates.clear()
        self.inpaint_results.clear()
        self.outpaint_previews.clear()
        if self.outpaint_preview_worker is not None:
            self.outpaint_preview_worker.entry = None
        self.outpaint_preview_error = None
        self.canvas.outpaint_mode = False
        self.inpaint_entry = None
        self.hidden_paths = set()
        self.canvas.clear()
        self._update_workspace()

    def toggle_arrange_mode(self, enabled):
        self.canvas.set_polygon_mode(False)
        self.arrange_mode = enabled
        self.camera_roll.set_grid_mode(enabled)
        self._update_workspace()
        if enabled:
            self.camera_roll.set_grid_size(self.grid_size)
        elif self.current_image_path:
            self.sync_selection(self.current_image_path)

    def _on_grid_size_changed(self, value):
        self.grid_size = value
        self.settings.setValue("grid_size", value)
        if self.arrange_mode:
            self.camera_roll.set_grid_size(value)

    def _on_rename_toggled(self, checked):
        self.rename_enabled = checked
        self.settings.setValue("rename_enabled", checked)
        self.rename_input.setEnabled(checked)

    def _on_rename_string_changed(self, text):
        self.rename_string = text
        self.settings.setValue("rename_string", text)

    def _on_downsample_toggled(self, checked):
        self.downsample_enabled = checked
        self.settings.setValue("downsample_enabled", checked)
        self.res_spin.setEnabled(checked)
        self.res_mode_combo.setEnabled(checked)
        self._update_image_info()

    def _on_items_reordered(self, new_paths):
        # Update internal tracking to match new order
        self.all_paths = new_paths
        self.path_to_index = {p: i for i, p in enumerate(self.all_paths)}
        
        # We also need to reorder the ImageList to keep them in sync
        # (Though it's hidden in arrange mode, it should be correct when we return)
        self.image_list.clear() # Simple way: clear and re-add
        for path in self.all_paths:
            self.image_list.add_image(self._entry_filename(path), path)
            
        # Re-apply strikeout for hidden paths
        for path in self.hidden_paths:
            idx = self.path_to_index[path]
            item = self.image_list.item(idx)
            font = item.font()
            font.setStrikeOut(True)
            item.setFont(font)
            item.setForeground(self.palette().color(QPalette.ColorRole.PlaceholderText))

    def reset_current_image(self):
        if self.current_image_path:
            # Reset canvas transforms and crop
            self.canvas.reset_transforms()
            self.canvas.reset_crop_rect()
            
            # Update internal data
            if self.current_image_path in self.image_data:
                data = self.image_data[self.current_image_path]
                data['rotation'] = 0.0
                data['flip_h'] = False
                data['flip_v'] = False
                data['crop'] = self.canvas.get_normalized_crop_rect()
                data['touched'] = True
            
            # Refresh UI
            self._refresh_thumbnail()
            self.canvas.update_fitting()
            self.canvas.update()

    def sync_selection(self, path):
        if path not in self.path_to_index:
            return
            
        idx = self.path_to_index[path]
        
        # Sync Image List
        if 0 <= idx < self.image_list.count():
            item = self.image_list.item(idx)
            self.image_list.setCurrentItem(item)
            self.image_list.scrollToItem(item)
                
        # Sync Camera Roll
        if 0 <= idx < self.camera_roll.count():
            item = self.camera_roll.item(idx)
            self.camera_roll.setCurrentItem(item)
            self.camera_roll.scrollToItem(item)

    def _on_camera_roll_double_clicked(self, item):
        self.toggle_hide(item.data(100))

    def _on_image_cached(self, path, image, _full_quality):
        # If the newly cached image is the one we are currently trying to display, update canvas
        if self.current_image_path and path == self._render_path(self.current_image_path):
            self.save_current_state()
            pixmap = QPixmap.fromImage(image)
            self.canvas.load_image(pixmap)
            
            # Restore state (since display_image might have been called but skipped load_image)
            if self.current_image_path in self.image_data:
                data = self.image_data[self.current_image_path]
                ratio = data.get('ratio', self._get_active_ratio())
                self._ensure_ratio_in_combo(ratio)
                self.canvas.set_aspect_ratio(ratio)
                
                # Restore Transform
                rot = data.get('rotation', 0)
                fh = data.get('flip_h', False)
                fv = data.get('flip_v', False)
                self.canvas.set_transform_state(rot, fh, fv)

                # Only restore if we have valid crop data AND the image was already touched/saved
                # This prevents "stub" crops from being applied to fresh images
                if 'crop' in data and data.get('touched', False):
                    self.canvas.restore_crop_rect(data['crop'])
                
            else:
                self.canvas.set_aspect_ratio(self._get_active_ratio())

            # Transition to preview mode if requested
            if self.canvas.preview_mode:
                 # Re-trigger fitting for the new image if not already handled
                 self.canvas.restore_crop_rect(self.canvas.norm_crop_rect)
            self._refresh_thumbnail()
            self._update_workspace()

    def _on_image_load_failed(self, path):
        if self.current_image_path and path == self._render_path(self.current_image_path):
            self._update_workspace()

    def _on_crop_changed(self):
        # Mark as touched if not already
        if self.current_image_path:
            if self.current_image_path not in self.image_data:
                 self.image_data[self.current_image_path] = {
                    'touched': True,
                    'crop': self.canvas.get_normalized_crop_rect(),
                    'ratio': self._get_active_ratio()
                }
            else:
                self.image_data[self.current_image_path]['touched'] = True
        
        self._update_image_info()
        if self.outpaint_visible_state is not None:
            entry, state = self.outpaint_visible_state
            if (not self.canvas.outpaint_mode or entry != self.current_image_path
                    or state[:3] != self._outpaint_geometry()):
                self.canvas.outpaint_preview = None
                self.outpaint_visible_state = None
        if self.canvas.outpaint_mode and self.canvas.preview_mode:
            self._queue_outpaint_preview()
        # Debounce to avoid too many updates while dragging
        self.thumb_update_timer.start(300)

    def _mark_current_as_touched(self):
        if self.current_image_path and self.canvas.pixmap_item:
            # Only act if the canvas actually has an image loaded
            # (prevents capturing stub crop from an empty/initializing canvas)
            
            # Ensure path exists in data
            if self.current_image_path not in self.image_data:
                 self.image_data[self.current_image_path] = {
                    'ratio': self._get_active_ratio()
                }
            
            # NOW capture the crop rect (canvas is guaranteed to be ready after 1s)
            self.image_data[self.current_image_path]['crop'] = self.canvas.get_normalized_crop_rect()
            rot, fh, fv = self.canvas.get_transform_state()
            self.image_data[self.current_image_path]['rotation'] = rot
            self.image_data[self.current_image_path]['flip_h'] = fh
            self.image_data[self.current_image_path]['flip_v'] = fv
            self.image_data[self.current_image_path]['touched'] = True
            
            # Refresh thumbnail to switch to crop AR
            self._refresh_thumbnail()

    def _refresh_thumbnail(self):
        if self.current_image_path and self.canvas.pixmap_item is not None:
            norm_rect = self.canvas.get_normalized_crop_rect()
            rot, fh, fv = self.canvas.get_transform_state()
            image, _ = self.image_cache.get_image(self._render_path(self.current_image_path))
            self.camera_roll.update_thumbnail(self.current_image_path, norm_rect, rot, fh, fv,
                                              outpaint=self.canvas.outpaint_mode, image=image)

    def _normalize_ratio_text(self, value):
        import math

        if value is None:
            return None

        text = str(value).strip().replace(" ", "").replace("/", ":")
        if text == self.CUSTOM_ASPECT_LABEL:
            return None

        parts = text.split(":")
        if len(parts) != 2:
            return None

        try:
            w = int(parts[0])
            h = int(parts[1])
        except ValueError:
            return None

        if w <= 0 or h <= 0:
            return None

        gcd = math.gcd(w, h)
        w //= gcd
        h //= gcd
        return f"{w}:{h}"

    def _get_active_ratio(self):
        ratio = self._normalize_ratio_text(self.aspect_combo.currentText())
        if ratio:
            return ratio
        return self._last_valid_ratio

    def _ensure_ratio_in_combo(self, ratio_text):
        if not ratio_text:
            return
        if self.aspect_combo.findText(ratio_text) != -1:
            return

        custom_idx = self.aspect_combo.findText(self.CUSTOM_ASPECT_LABEL)
        insert_idx = custom_idx if custom_idx >= 0 else self.aspect_combo.count()
        self.aspect_combo.insertItem(insert_idx, ratio_text)

    def _prompt_custom_ratio(self):
        seed = self._last_valid_ratio
        while True:
            ratio_text, ok = QInputDialog.getText(
                self,
                "Custom Aspect Ratio",
                "Enter aspect ratio as W:H",
                text=seed
            )
            if not ok:
                return None

            normalized = self._normalize_ratio_text(ratio_text)
            if normalized:
                return normalized

            QMessageBox.warning(
                self,
                "Invalid Ratio",
                "Please enter a positive ratio in W:H format, for example 3:2."
            )
            seed = ratio_text

    def _on_aspect_combo_changed(self, text):
        if text == self.CUSTOM_ASPECT_LABEL:
            custom_ratio = self._prompt_custom_ratio()
            if not custom_ratio:
                self.aspect_combo.blockSignals(True)
                self.aspect_combo.setCurrentText(self._last_valid_ratio)
                self.aspect_combo.blockSignals(False)
                return

            self._ensure_ratio_in_combo(custom_ratio)
            self.aspect_combo.blockSignals(True)
            self.aspect_combo.setCurrentText(custom_ratio)
            self.aspect_combo.blockSignals(False)
            text = custom_ratio

        normalized = self._normalize_ratio_text(text)
        if not normalized:
            self.aspect_combo.blockSignals(True)
            self.aspect_combo.setCurrentText(self._last_valid_ratio)
            self.aspect_combo.blockSignals(False)
            return

        if normalized != text:
            self._ensure_ratio_in_combo(normalized)
            self.aspect_combo.blockSignals(True)
            self.aspect_combo.setCurrentText(normalized)
            self.aspect_combo.blockSignals(False)

        self._last_valid_ratio = normalized
        self.update_aspect_ratio(normalized)

    def _toggle_skip_current(self):
        if self.current_image_path:
            self.toggle_hide(self.current_image_path)

    def _remove_current(self):
        if self.current_image_path:
            self.remove_image(self.current_image_path)

    def toggle_hide(self, path):
        if path in self.hidden_paths:
            self.hidden_paths.remove(path)
            hidden = False
        else:
            self.hidden_paths.add(path)
            hidden = True
        
        # Update Camera Roll Visuals
        self.camera_roll.set_hidden(path, hidden)
        
        # Update Image List Visuals
        if path in self.path_to_index:
            idx = self.path_to_index[path]
            item = self.image_list.item(idx)
            if hidden:
                font = item.font()
                font.setStrikeOut(True)
                item.setFont(font)
                item.setForeground(self.palette().color(QPalette.ColorRole.PlaceholderText))
            else:
                font = item.font()
                font.setStrikeOut(False)
                item.setFont(font)
                item.setData(Qt.ItemDataRole.ForegroundRole, None)

        self._update_workspace()

    def remove_image(self, path):
        if path not in self.path_to_index:
            return
            
        # Is it the current image?
        if self.current_image_path == path:
            # Try to select next image
            idx = self.path_to_index[path]
            next_path = None
            if idx + 1 < len(self.all_paths):
                next_path = self.all_paths[idx + 1]
            elif idx - 1 >= 0:
                next_path = self.all_paths[idx - 1]
                
            if next_path:
                self.display_image(next_path)
            else:
                self.canvas.clear()
                self.current_image_path = None

        # Remove from internal lists
        old_idx = self.path_to_index[path]
        self.all_paths.pop(old_idx)
        if path in self.hidden_paths:
            self.hidden_paths.remove(path)
        if path in self.image_data:
            del self.image_data[path]
        self.duplicates.pop(path, None)
        self.info_workers.pop(path, None)
        self.inpaint_results.pop(path, None)
        self.outpaint_previews.pop(path, None)
        if self.outpaint_preview_worker is not None and self.outpaint_preview_worker.entry == path:
            self.outpaint_preview_worker.entry = None
        if path == self.inpaint_entry:
            self.inpaint_entry = None
            
        # Rebuild path_to_index
        self.path_to_index = {p: i for i, p in enumerate(self.all_paths)}
        
        # Update UI components
        # Image list
        item = self.image_list.takeItem(old_idx)
        del item
        
        # Camera roll
        self.camera_roll.remove_path(path)
        
        # Sync selection if we moved to next
        if self.current_image_path:
            self.sync_selection(self.current_image_path)
        self._update_workspace()

    def _update_workspace(self):
        has_images = bool(self.all_paths)
        has_image = self.canvas.pixmap_item is not None
        visible = sum(1 for path in self.all_paths if path not in self.hidden_paths)
        show_editor = has_images and not self.arrange_mode
        entering_editor = show_editor and self.editor_container.isHidden()
        self.empty_state.setVisible(not has_images)
        self.editor_container.setVisible(show_editor)
        self.arrange_toolbar.setVisible(has_images and self.arrange_mode)
        self.camera_roll.setVisible(has_images)
        self.main_layout.setStretchFactor(self.camera_roll, int(self.arrange_mode))
        self.export_toolbar.setVisible(has_images)
        self.arrange_btn.setVisible(not self.arrange_mode)
        can_export = visible > 0 and self.inpaint_worker is None
        self.arrange_btn.setEnabled(can_export)
        self.export_new_btn.setEnabled(can_export)
        self.export_btn.setEnabled(can_export)
        self.export_btn.setText(f"Export ({visible})")
        images = "image" if visible == 1 else "images"
        self.export_new_btn.setAccessibleName(f"Export {visible} {images} as new files")

        self.canvas.set_navigation_enabled(visible > 1)
        self.transform_tools.setEnabled(has_image)
        self.preview_btn.setEnabled(has_image)
        self.preview_btn.setChecked(self.canvas.preview_mode)
        self.info_btn.setEnabled(has_image)
        self._update_image_info()
        self.canvas_status.setVisible(show_editor and not has_image)
        if show_editor and not has_image:
            error = self.image_cache.errors.get(self._render_path(self.current_image_path))
            self.canvas_status.setText("Couldn’t open this image" if error else "Loading image…")
            self.canvas_status.setToolTip(error or "")
        self.duplicate_btn.setEnabled(has_image)
        self.skip_btn.setText("Unskip" if self.current_image_path in self.hidden_paths else "Skip")
        self._update_inpaint_controls()
        if entering_editor:
            self.canvas.setFocus()
