"""Edits the properties of the selected clip."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFontComboBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget,
)  # fmt: skip

from ..commands.property_cmds import SetClipProperties
from ..commands.timeline_cmds import SetTransition
from ..controllers.project_controller import ProjectController
from ..domain.model import Clip
from ..domain.time import seconds_to_frames
from ..domain.transitions import TRANSITION_LABELS, Transition

NO_TRANSITION = "None"
DEFAULT_TRANSITION_SECONDS = 1


class NumberField(QWidget):
    """A slider and a spin box showing the same value."""

    value_changed = Signal(float)
    pressed = Signal()

    def __init__(self, name: str, low: float, high: float, suffix: str = "", decimals: int = 0) -> None:
        super().__init__()
        self._factor = 10**decimals
        self.spin = QDoubleSpinBox(
            minimum=low, maximum=high, decimals=decimals, suffix=suffix, keyboardTracking=False
        )
        self.spin.setSingleStep(0.1 if decimals else 1)
        self.spin.setFixedWidth(84)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(round(low * self._factor), round(high * self._factor))
        self.slider.setAccessibleName(name)
        self.spin.setAccessibleName(name)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.spin)
        self.slider.sliderPressed.connect(self.pressed)
        self.slider.valueChanged.connect(lambda v: self.spin.setValue(v / self._factor))
        self.spin.valueChanged.connect(self._spun)

    def _spun(self, value: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(round(value * self._factor))
        self.slider.blockSignals(False)
        self.value_changed.emit(value)

    def show_value(self, value: float) -> None:
        """Update without reporting a change."""
        self.spin.blockSignals(True)
        self.spin.setValue(value)
        self.spin.blockSignals(False)
        self.slider.blockSignals(True)
        self.slider.setValue(round(value * self._factor))
        self.slider.blockSignals(False)

    def set_maximum(self, high: float) -> None:
        self.spin.blockSignals(True)
        self.slider.blockSignals(True)
        self.spin.setMaximum(high)
        self.slider.setMaximum(round(high * self._factor))
        self.spin.blockSignals(False)
        self.slider.blockSignals(False)


class ColorButton(QPushButton):
    picked = Signal(str)

    def __init__(self, name: str, alpha: bool = False) -> None:
        super().__init__()
        self.alpha, self.title = alpha, name
        self.setAccessibleName(name)
        self.clicked.connect(self._choose)
        self.show_color("#FFFFFF")

    def show_color(self, value: str) -> None:
        self.value = value
        c = QColor(value)
        ink = "#000" if c.lightness() > 128 else "#FFF"
        self.setText(c.name().upper() + (f" · {c.alphaF():.0%}" if self.alpha else ""))
        self.setStyleSheet(f"background: {c.name()}; color: {ink};")

    def _choose(self) -> None:
        option = QColorDialog.ColorDialogOption
        options = option.ShowAlphaChannel if self.alpha else option(0)
        c = QColorDialog.getColor(QColor(self.value), self, self.title, options)
        if c.isValid():
            form = QColor.NameFormat.HexArgb if self.alpha else QColor.NameFormat.HexRgb
            self.picked.emit(c.name(form).upper())


class InspectorPanel(QScrollArea):
    def __init__(self, controller: ProjectController) -> None:
        super().__init__()
        self.controller = controller
        self._gesture = 0
        self._idle = QTimer(self, singleShot=True, interval=800)
        self._idle.timeout.connect(self._new_gesture)
        self.setWidgetResizable(True)
        self.setMinimumWidth(270)
        self.hint = QLabel("Select a clip to edit its properties.")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        self.name = QLabel()
        self.name.setWordWrap(True)
        self.groups: dict[str, QGroupBox] = {}
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(self.hint)
        layout.addWidget(self.name)
        for group in (self._text_group(), self._picture_group(), self._crop_group(),
                      self._audio_group(), self._fade_group(), self._transition_group()):  # fmt: skip
            layout.addWidget(group)
        layout.addStretch()
        self.setWidget(body)
        controller.changed.connect(self.refresh)
        controller.selection_changed.connect(self._selected)
        self.refresh()

    # --- building --------------------------------------------------------

    def _group(self, key: str, title: str) -> QFormLayout:
        box = QGroupBox(title)
        self.groups[key] = box
        form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        return form

    def _number(self, form, label, low, high, apply, suffix="", decimals=0) -> NumberField:
        field = NumberField(label, low, high, suffix, decimals)
        field.pressed.connect(self._new_gesture)
        field.value_changed.connect(apply)
        form.addRow(label, field)
        return field

    def _text_group(self) -> QGroupBox:
        form = self._group("text", "Text")
        self.text = QPlainTextEdit()
        self.text.setFixedHeight(70)
        self.text.setTabChangesFocus(True)
        self.text.setAccessibleName("Title text")
        self.text.textChanged.connect(lambda: self._set_text(content=self.text.toPlainText()))
        form.addRow(self.text)
        self.font_box = QFontComboBox()
        self.font_box.currentFontChanged.connect(lambda f: self._set_text(font_family=f.family()))
        form.addRow("Font", self.font_box)
        self.font_size = self._number(form, "Size", 8, 500, lambda v: self._set_text(font_size=int(v)), " px")
        self.text_color = ColorButton("Text colour")
        self.text_color.picked.connect(lambda c: self._set_text(color=c))
        form.addRow("Colour", self.text_color)
        self.align = QComboBox()
        self.align.addItems(["Left", "Center", "Right"])
        self.align.currentTextChanged.connect(lambda a: self._set_text(align=a.lower()))
        form.addRow("Align", self.align)
        self.box_on = QCheckBox("Background box")
        self.box_on.toggled.connect(
            lambda on: self._set_text(background=self.box_color.value if on else None)
        )
        self.box_color = ColorButton("Background colour", alpha=True)
        self.box_color.show_color("#B3000000")
        self.box_color.picked.connect(lambda c: self._set_text(background=c))
        form.addRow(self.box_on)
        form.addRow("Box colour", self.box_color)
        self.text_x = self._number(form, "Left–right", -100, 100, lambda v: self._set_pair("text", 0, v), " %")
        self.text_y = self._number(form, "Up–down", -100, 100, lambda v: self._set_pair("text", 1, v), " %")
        return self.groups["text"]

    def _picture_group(self) -> QGroupBox:
        form = self._group("picture", "Picture")
        self.opacity = self._number(form, "Opacity", 0, 100, lambda v: self._set(opacity=v / 100), " %")
        self.pos_x = self._number(form, "Left–right", -200, 200, lambda v: self._set_pair("clip", 0, v), " %")
        self.pos_y = self._number(form, "Up–down", -200, 200, lambda v: self._set_pair("clip", 1, v), " %")
        self.scale_field = self._number(form, "Scale", 1, 500, lambda v: self._set(scale=v / 100), " %")
        self.rotation = self._number(form, "Rotation", -180, 180, lambda v: self._set(rotation=v), "°", 1)
        reset = QPushButton("Reset picture")
        reset.clicked.connect(
            lambda: self._set(opacity=1.0, position=(0.0, 0.0), scale=1.0, rotation=0.0)
        )
        form.addRow(reset)
        return self.groups["picture"]

    def _crop_group(self) -> QGroupBox:
        form = self._group("crop", "Crop")
        self.crop = [
            self._number(form, side, 0, 100, lambda v, i=i: self._set_crop(i, int(v)), " px")
            for i, side in enumerate(("Left", "Top", "Right", "Bottom"))
        ]
        return self.groups["crop"]

    def _audio_group(self) -> QGroupBox:
        form = self._group("audio", "Sound")
        self.volume = self._number(form, "Volume", 0, 200, lambda v: self._set(volume=v / 100), " %")
        return self.groups["audio"]

    def _fade_group(self) -> QGroupBox:
        form = self._group("fade", "Fades")
        self.fade_in = self._number(form, "Fade in", 0, 10, lambda v: self._set(fade_in=self._frames(v)), " s", 2)
        self.fade_out = self._number(form, "Fade out", 0, 10, lambda v: self._set(fade_out=self._frames(v)), " s", 2)
        return self.groups["fade"]

    def _transition_group(self) -> QGroupBox:
        form = self._group("transition", "Transition from previous clip")
        self.transition = QComboBox()
        self.transition.addItem(NO_TRANSITION, None)
        for kind, label in TRANSITION_LABELS.items():
            self.transition.addItem(label, kind)
        self.transition.currentIndexChanged.connect(lambda _: self._set_transition())
        form.addRow("Type", self.transition)
        self.transition_length = self._number(
            form, "Length", 0.04, 10, lambda _: self._set_transition(), " s", 2
        )
        self.transition_hint = QLabel("Place this clip directly after another to add a transition.")
        self.transition_hint.setObjectName("hint")
        self.transition_hint.setWordWrap(True)
        form.addRow(self.transition_hint)
        return self.groups["transition"]

    # --- applying --------------------------------------------------------

    def _new_gesture(self) -> None:
        self._gesture += 1

    def _token(self) -> tuple:
        """Changes in quick succession share a token and so one undo step."""
        self._idle.start()
        return ("inspector", self._gesture)

    def _clip(self) -> Clip | None:
        found = self.controller.selected_clip() if self.controller.project else None
        return found[1] if found else None

    def _frames(self, seconds: float) -> int:
        return seconds_to_frames(Fraction(seconds), self.controller.project.settings.fps)

    def _set(self, **changes) -> None:
        clip = self._clip()
        if clip and not self.controller.execute(SetClipProperties(clip.id, self._token(), **changes)):
            self.refresh()  # put the refused value back

    def _set_text(self, **changes) -> None:
        clip = self._clip()
        if clip and clip.text:
            self._set(text=replace(clip.text, **changes))

    def _set_pair(self, owner: str, axis: int, percent: float) -> None:
        clip = self._clip()
        if clip is None:
            return
        pair = list(clip.text.position if owner == "text" else clip.position)
        pair[axis] = percent / 100
        if owner == "text":
            self._set_text(position=tuple(pair))
        else:
            self._set(position=tuple(pair))

    def _set_crop(self, side: int, pixels: int) -> None:
        if clip := self._clip():
            crop = list(clip.crop)
            crop[side] = pixels
            self._set(crop=tuple(crop))

    def _set_transition(self) -> None:
        clip = self._clip()
        if clip is None:
            return
        kind = self.transition.currentData()
        new = None
        if kind:
            seconds = self.transition_length.spin.value()
            if clip.transition_in is None:
                seconds = DEFAULT_TRANSITION_SECONDS
            new = Transition(kind, max(1, self._frames(seconds)))
        if not self.controller.execute(SetTransition(clip.id, new, self._token())):
            self.refresh()

    # --- showing ---------------------------------------------------------

    def _selected(self) -> None:
        self._new_gesture()
        self.refresh()

    def refresh(self) -> None:
        found = self.controller.selected_clip() if self.controller.project else None
        count = len(self.controller.selection)
        self.hint.setVisible(found is None)
        self.hint.setText(
            f"{count} clips selected. Select one clip to edit its properties."
            if count > 1 else "Select a clip to edit its properties."
        )  # fmt: skip
        self.name.setVisible(found is not None)
        if found is None:
            for group in self.groups.values():
                group.hide()
            return
        track, clip = found
        project = self.controller.project
        kind = project.clip_kind(clip)
        asset = project.assets.get(clip.asset_id)
        self.name.setText(f"<b>{project.clip_name(clip).replace('<', '&lt;')}</b>")
        self.groups["text"].setVisible(kind == "text")
        self.groups["picture"].setVisible(kind in ("video", "image"))
        self.groups["crop"].setVisible(kind in ("video", "image"))
        self.groups["audio"].setVisible(bool(asset and asset.has_audio))
        self.groups["fade"].setVisible(True)
        self.groups["transition"].setVisible(track.kind == "video")
        for group in self.groups.values():
            group.setEnabled(not track.locked)

        seconds = float(1 / project.settings.fps)
        for field, value in ((self.fade_in, clip.fade_in), (self.fade_out, clip.fade_out)):
            field.set_maximum(min(10.0, clip.duration * seconds))
            field.show_value(value * seconds)
        self.volume.show_value(clip.volume * 100)
        self.opacity.show_value(clip.opacity * 100)
        self.pos_x.show_value(clip.position[0] * 100)
        self.pos_y.show_value(clip.position[1] * 100)
        self.scale_field.show_value(clip.scale * 100)
        self.rotation.show_value(clip.rotation)
        if asset and asset.width:
            for i, field in enumerate(self.crop):
                field.set_maximum((asset.width, asset.height)[i % 2] - 1)
                field.show_value(clip.crop[i])
        if clip.text:
            self._show_text(clip)
        if track.kind == "video":
            self._show_transition(track, clip, seconds)

    def _show_text(self, clip: Clip) -> None:
        text = clip.text
        widgets = (self.text, self.font_box, self.align, self.box_on)
        for widget in widgets:
            widget.blockSignals(True)
        if self.text.toPlainText() != text.content:  # keep the cursor while typing
            self.text.setPlainText(text.content)
        self.font_box.setCurrentFont(QFont(text.font_family))
        self.align.setCurrentText(text.align.capitalize())
        self.box_on.setChecked(text.background is not None)
        for widget in widgets:
            widget.blockSignals(False)
        self.font_size.show_value(text.font_size)
        self.text_color.show_color(text.color)
        if text.background:
            self.box_color.show_color(text.background)
        self.box_color.setEnabled(text.background is not None)
        self.text_x.show_value(text.position[0] * 100)
        self.text_y.show_value(text.position[1] * 100)

    def _show_transition(self, track, clip: Clip, seconds: float) -> None:
        previous = track.clip_before(clip)
        self.transition.setEnabled(previous is not None)
        self.transition_hint.setVisible(previous is None)
        current = clip.transition_in
        self.transition.blockSignals(True)
        self.transition.setCurrentIndex(self.transition.findData(current.kind if current else None))
        self.transition.blockSignals(False)
        self.transition_length.setEnabled(current is not None)
        if current:
            self.transition_length.set_maximum(
                min(10.0, min(previous.duration, clip.duration) * seconds)
            )
            self.transition_length.show_value(current.duration * seconds)
