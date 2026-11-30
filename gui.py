# cropall: a tiny batch image processing app to crop pictures in less clicks
#
# Copyright (C) 2015-2024 Pyarelal Knowles
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.


# README:
# this script needs
# 1.  python 3.x  https://www.python.org/downloads/
#               also python-tk and python-imaging-tk
# 2.  imagemagick http://www.imagemagick.org/script/binary-releases.php#windows
# 3.  both added to PATH http://stackoverflow.com/questions/6318156/adding-python-path-on-windows-7

# 4. If "import Image" fails below, do this...
#       install pip http://stackoverflow.com/questions/4750806/how-to-install-pip-on-windows
#       run "pip install Pillow"
#       or on linux install python-pillow and python-pillow-tk http://stackoverflow.com/questions/10630736/no-module-named-image-tk

import math
import os
import logging
from io import BytesIO

import box
import numpy as np
from crop_geometry import normalize_crop_coords
from output_naming import has_numbered_output, next_numbered_output_path
import video_support
from tkinter import *
from tkinter.ttk import *
from ttkthemes import ThemedTk
from tkinter.messagebox import showerror, showinfo
from PIL import ImageOps
from PIL import ImageTk
from PIL import Image

__version__ = "0.9"

logger = logging.getLogger("cropall")
logger.setLevel(logging.DEBUG)


def clamp(x, a, b):
    return min(max(x, a), b)


class App(ThemedTk):
    def __init__(self, config, cropper, input_folder, images, output_folder):
        super().__init__(theme="breeze")

        self.configfile = config
        self.cropper = cropper
        self.input_folder = input_folder
        self.images = images
        self.output_folder = output_folder

        self.wm_title("cropall")

        # Initial size based on screen dpi
        dpi = self.winfo_fpixels("1i")
        self.geometry("{}x{}".format(int(dpi * 16), int(dpi * 8)))

        logger.info("Initializing GUI")

        about_text = (
            f"cropall version {__version__}\n\nCopyright (C) 2015-2024 Pyarelal Knowles\n\n"
            + "A small cross-platform python script to interactively crop and resize lots"
            + " of images images quickly. Image editors like gimp take way too long to "
            + "start, open an image, crop it, export it. A batch job/script can automate"
            + " it but everything gets cropped at the same positions. This app sits in "
            + "the middle, automating loading/clicking crop/save/next so your amazing "
            + "human vision can be used to quickly select what needs to be cropped and "
            + "not wasted on navigating clunky GUI hierarchies.\n\n"
            + "Controls:\n"
            + "  <space>        - crop and advance to next media file\n"
            + "                   (with Multi-crop: crop and stay on this file)\n"
            + "  <left>/<right> - previous/next media file\n"
            + "  scroll mouse   - adjust crop size when using scroll mode\n"
            + "  +10 frames     - preview a later video frame\n"
            + "  Lock ratio     - constrain the selection to the chosen ratio\n"
            + "  Multi-crop     - save numbered crops (name_1, name_2, ...) of\n"
            + "                   one file; press Next when you are done\n"
            + "  Crop: W x H    - pixel size of the current crop selection,\n"
            + "                   with megapixels (MP) and the square root of the\n"
            + "                   total pixel count (√px)\n"
        )

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.image_orig = None
        self.image = None
        self.delayed_resize_id = None
        self.preview = None
        self.current_is_video = False
        self.video_frame_number = 0
        self.video_frame_available = True

        self.displayed_crop_rectangle = None
        self.verti_aux_item = None
        self.horiz_aux_item = None

        # Created with the control bar below; kept as attributes here so
        # update helpers can run before/without them.
        self.crop_size_label = None
        self.crop_status = None

        # "click-drag" selection rectangle
        self.mouse_position = box.Size2D(0, 0)
        self.mouse_selection = box.Box2D(box.Size2D(0, 0), box.Size2D(1, 1))

        # "scroll" selection center and crop index
        self.scroll_crop_width = 1
        self.current = 0

        self.shift_pressed = False

        self.selection_mode = StringVar()
        self.selection_mode.set(
            self.configfile.get("selection", "mode", fallback="scroll")
        )
        self.aspect_vars = (StringVar(), StringVar())
        self.aspect_vars[0].set(self.configfile.getint("selection", "aspect_width"))
        self.aspect_vars[1].set(self.configfile.getint("selection", "aspect_height"))
        self.resize_vars = (StringVar(), StringVar())
        self.resize_vars[0].set(self.configfile.getint("cropper", "resize_width"))
        self.resize_vars[1].set(self.configfile.getint("cropper", "resize_height"))
        self.divisible_by_var = StringVar()
        self.divisible_by_var.set(
            self.configfile.get("selection", "divisible_by", fallback="")
        )
        self.fixed_aspect = IntVar()
        self.fixed_aspect.set(
            1 if self.configfile.getboolean("selection", "fixed_aspect") else 0
        )
        self.multi_crop = IntVar()
        self.multi_crop.set(
            1
            if self.configfile.getboolean("cropper", "multi_crop", fallback=False)
            else 0
        )

        self.controls = Frame(self)
        self.controls.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self.controls.columnconfigure(12, weight=1)

        selection_mode_options = ("click-drag", "scroll")
        Label(self.controls, text="Selection").grid(
            row=0, column=0, sticky="w", padx=(4, 2), pady=2
        )
        self.selection_mode_dropdown = OptionMenu(
            self.controls,
            self.selection_mode,
            self.selection_mode.get(),
            *selection_mode_options,
        )
        self.selection_mode_dropdown.grid(row=0, column=1, sticky="w", padx=2, pady=2)

        self.fixed_aspect_check = Checkbutton(
            self.controls, text="Lock ratio", variable=self.fixed_aspect
        )
        self.fixed_aspect_check.grid(row=0, column=2, sticky="w", padx=(8, 2), pady=2)
        Label(self.controls, text="Aspect").grid(
            row=0, column=3, sticky="w", padx=(4, 2), pady=2
        )
        Entry(self.controls, textvariable=self.aspect_vars[0], width=4).grid(
            row=0, column=4, sticky="w", padx=1, pady=2
        )
        Label(self.controls, text=":").grid(row=0, column=5, sticky="w", padx=1, pady=2)
        Entry(self.controls, textvariable=self.aspect_vars[1], width=4).grid(
            row=0, column=6, sticky="w", padx=1, pady=2
        )

        Label(self.controls, text="Divisible by").grid(
            row=0, column=7, sticky="w", padx=(10, 2), pady=2
        )
        validate_divisor = (self.register(self.validate_divisor_input), "%P")
        self.divisible_by_entry = Entry(
            self.controls,
            textvariable=self.divisible_by_var,
            width=5,
            validate="key",
            validatecommand=validate_divisor,
        )
        self.divisible_by_entry.grid(row=0, column=8, sticky="w", padx=1, pady=2)
        self.divisible_status = Label(self.controls, text="", foreground="firebrick")
        self.divisible_status.grid(row=0, column=9, sticky="w", padx=(2, 8), pady=2)

        self.video_frame_button = Button(
            self.controls, text="+10 frames", command=self.advance_video_frame
        )
        self.video_frame_button.grid(row=0, column=10, sticky="w", padx=(8, 2), pady=2)
        self.video_frame_status = Label(self.controls, text="")
        self.video_frame_status.grid(row=0, column=11, sticky="w", padx=2, pady=2)

        Label(self.controls, text="Resize limit").grid(
            row=1, column=0, sticky="w", padx=(4, 2), pady=2
        )
        Entry(self.controls, textvariable=self.resize_vars[0], width=7).grid(
            row=1, column=1, sticky="w", padx=2, pady=2
        )
        Label(self.controls, text="×").grid(
            row=1, column=2, sticky="w", padx=1, pady=2
        )
        Entry(self.controls, textvariable=self.resize_vars[1], width=7).grid(
            row=1, column=3, sticky="w", padx=2, pady=2
        )

        self.previous_button = Button(self.controls, text="Prev", command=self.previous)
        self.previous_button.grid(row=1, column=5, sticky="nsew", padx=2, pady=2)
        self.next_button = Button(self.controls, text="Next", command=self.next)
        self.next_button.grid(row=1, column=6, sticky="nsew", padx=2, pady=2)
        self.copy_button = Button(self.controls, text="Copy", command=self.copy_next)
        self.copy_button.grid(row=1, column=7, sticky="nsew", padx=2, pady=2)
        self.resize_button = Button(
            self.controls, text="Resize", command=self.resize_next
        )
        self.resize_button.grid(row=1, column=8, sticky="nsew", padx=2, pady=2)
        self.crop_button = Button(self.controls, text="Crop", command=self.crop_next)
        self.crop_button.grid(row=1, column=9, sticky="nsew", padx=2, pady=2)

        self.multi_crop_check = Checkbutton(
            self.controls, text="Multi-crop", variable=self.multi_crop
        )
        self.multi_crop_check.grid(row=1, column=10, sticky="w", padx=(10, 2), pady=2)
        # Size of the current selection in source-image pixels. Shown
        # whether or not Multi-crop is active.
        self.crop_size_label = Label(self.controls, text="Crop: —")
        self.crop_size_label.grid(row=1, column=11, sticky="w", padx=(8, 2), pady=2)
        # In Multi-crop mode the view does not change after a crop, so
        # confirm what was just written.
        self.crop_status = Label(self.controls, text="")
        self.crop_status.grid(row=1, column=12, sticky="w", padx=(8, 2), pady=2)

        self.menubar = Menu(self)
        self.options_menu = Menu(self.menubar)
        self.perfect_pixel_ratio = IntVar()
        self.options_menu.add_checkbutton(
            label="Perfect Pixel Ratio", variable=self.perfect_pixel_ratio
        )
        self.show_guides = IntVar()
        self.options_menu.add_checkbutton(
            label="Show guides", variable=self.show_guides
        )
        self.resize_after_crop = IntVar()
        self.options_menu.add_checkbutton(
            label="Resize Cropped Image", variable=self.resize_after_crop
        )
        self.confirm_overwrite = IntVar()
        self.options_menu.add_checkbutton(
            label="Confirm before overwriting", variable=self.confirm_overwrite
        )
        self.help_menu = Menu(self.menubar)
        self.help_menu.add_command(
            label="About", command=lambda: showinfo("About", about_text)
        )
        self.menubar.add_cascade(label="Options", menu=self.options_menu)
        self.menubar.add_cascade(label="Help", menu=self.help_menu)
        self.configure(relief="flat", background="gray", menu=self.menubar)

        self.image_label = Canvas(self, highlightthickness=0, bg="grey")
        self.image_label.grid(row=0, column=0, sticky="nw", padx=0, pady=0)
        self.c = self.image_label

        self.preview_label = Label(self, relief=FLAT, borderwidth=0)
        self.preview_label.grid(row=0, column=1, sticky="nw", padx=0, pady=0)

        self.perfect_pixel_ratio.set(
            1 if self.configfile.getboolean("selection", "perfect_pixel_ratio") else 0
        )
        self.show_guides.set(
            1 if self.configfile.getboolean("selection", "show_guides") else 0
        )
        self.resize_after_crop.set(
            1 if self.configfile.getboolean("cropper", "resize") else 0
        )
        self.confirm_overwrite.set(
            1 if self.configfile.getboolean("cropper", "confirm_overwrite") else 0
        )

        self.aspect_vars[0].trace("w", self.on_option_changed)
        self.aspect_vars[1].trace("w", self.on_option_changed)
        self.resize_vars[0].trace("w", self.on_option_changed)
        self.resize_vars[1].trace("w", self.on_option_changed)
        self.divisible_by_var.trace("w", self.on_option_changed)
        self.perfect_pixel_ratio.trace("w", self.on_option_changed)
        self.multi_crop.trace("w", self.on_option_changed)
        self.fixed_aspect.trace("w", self.on_fixed_aspect_changed)
        self.show_guides.trace("w", self.on_option_changed)
        self.resize_after_crop.trace("w", self.on_option_changed)
        self.confirm_overwrite.trace("w", self.on_option_changed)
        self.selection_mode.trace("w", self.on_selection_mode_changed)
        if not self.fixed_aspect.get() and self.selection_mode.get() == "scroll":
            self.selection_mode.set("click-drag")
        self.bind("<Configure>", self.on_resize)
        self.bind("<space>", self.crop_next)
        self.bind("<Right>", self.next)
        self.bind("<Left>", self.previous)
        self.bind("d", self.next)
        self.bind("a", self.previous)
        self.image_label.bind("<ButtonPress-1>", self.on_mouse_down)
        self.image_label.bind("<B1-Motion>", self.on_mouse_drag)
        self.image_label.bind("<ButtonRelease-1>", self.on_mouse_up)
        self.bind("<KeyPress-Shift_L>", self.on_shift_press)
        self.bind("<KeyRelease-Shift_L>", self.on_shift_release)
        self.bind("<Escape>", self.remove_focus)
        self.bind("<Button-4>", self.on_mouse_scroll)
        self.bind("<Button-5>", self.on_mouse_scroll)
        self.bind("<MouseWheel>", self.on_mouse_scroll)

        logger.warning("Checking for existing crops")
        self.current = 0
        while self.current < len(self.images) and self.already_cropped(
            self.images[self.current]
        ):
            logger.warning(
                "Skipping " + self.images[self.current] + ". Already cropped."
            )
            self.current += 1

        # Trigger a resize to set self.display_area
        self.display_area = box.Size2D(-1, -1)
        self.update()

        # Load the first image
        self.current += 1
        self.previous()

    def already_cropped(self, filename):
        """True if an output already exists for ``filename``.

        A plain (un-numbered) output always counts. Numbered multi-crop
        outputs only count while Multi-crop is active, so the start-up
        "skip already cropped files" behaviour is unchanged otherwise.
        """
        if os.path.exists(os.path.join(self.output_folder, filename)):
            return True
        return bool(
            self.multi_crop.get() and has_numbered_output(self.output_folder, filename)
        )

    def validate_divisor_input(self, value):
        return value == "" or value.isdigit()

    def divisible_by(self):
        value = self.divisible_by_var.get().strip()
        if not value:
            return 1
        try:
            divisor = int(value)
        except ValueError:
            raise ValueError("Divisible by must be a positive integer") from None
        if divisor < 1:
            raise ValueError("Divisible by must be a positive integer")
        return divisor

    def aspect(self):
        try:
            return box.Size2D(
                max(1, int(self.aspect_vars[0].get())),
                max(1, int(self.aspect_vars[1].get())),
            )
        except (TypeError, ValueError):
            return box.Size2D(1, 1)

    def on_fixed_aspect_changed(self, event, var1, var2):
        if not self.fixed_aspect.get() and self.selection_mode.get() == "scroll":
            self.selection_mode.set("click-drag")
        self.on_option_changed(event, var1, var2)

    def on_selection_mode_changed(self, event, var1, var2):
        if not self.fixed_aspect.get() and self.selection_mode.get() == "scroll":
            self.selection_mode.set("click-drag")
            return
        self.on_option_changed(event, var1, var2)

    def scroll_crop_size(self):
        aspect = self.aspect()
        return (
            self.scroll_crop_width,
            (self.scroll_crop_width * aspect[1]) / aspect[0],
        )

    def image_crop_box(self, strict=False):
        """Return the final crop box in source-image pixel coordinates."""
        image_box = box.Box2D.scale_down(self.image_size, self.image_area)

        if self.selection_mode.get() == "click-drag":
            image_mouse_box = (self.mouse_selection - image_box).scaled(
                image_box.size, self.image_size
            )
            requested_box = image_mouse_box.positive_size()
        else:
            # Scroll mode is only available with a locked aspect ratio.
            region = box.Box2D(
                ((self.mouse_position - image_box.offset) * self.image_size)
                / image_box.size,
                self.scroll_crop_size(),
            )
            region.offset -= (region.size / 2).astype(int)
            requested_box = region.clamped(self.image_size)

        aspect = (
            tuple(int(value) for value in self.aspect())
            if self.fixed_aspect.get()
            else None
        )
        alignment = 2 if self.current_is_video else 1
        requested_coords = requested_box.coords().tolist()
        try:
            coords = normalize_crop_coords(
                requested_coords,
                self.image_size,
                divisor=self.divisible_by(),
                aspect=aspect,
                alignment=alignment,
            )
            self.divisible_status.configure(text="")
        except ValueError as error:
            self.divisible_status.configure(
                text=(
                    "Enter a positive integer"
                    if "positive integer" in str(error)
                    else "Too large for this media"
                )
            )
            if strict:
                raise
            # Keep the preview drawable while an invalid constraint is being
            # edited. Cropping itself still requires a valid constraint.
            coords = normalize_crop_coords(
                requested_coords,
                self.image_size,
                divisor=1,
                aspect=aspect,
                alignment=alignment,
            )

        return box.Box2D.from_min_max(
            box.Size2D(coords[0], coords[1]),
            box.Size2D(coords[2], coords[3]),
        )

    def displayed_crop_box(self, crop_box=None):
        "Return a crop box in display coordinates, relative to the image area."
        image_box = box.Box2D.scale_down(self.image_size, self.image_area)
        orig_crop = crop_box if crop_box is not None else self.image_crop_box()
        display_crop = orig_crop.scaled(self.image_size, image_box.size)
        return display_crop

    def update_crop_dimensions(self, crop_box=None):
        """Show the size of the selected crop area in source pixels.

        This is the size of the region that Crop will cut out (before any
        optional resize-down), and is shown regardless of Multi-crop.
        """
        if self.crop_size_label is None:
            return
        if crop_box is None:
            crop_box = self.image_crop_box()
        width, height = (int(value) for value in crop_box.size)
        total_pixels = width * height
        megapixels = total_pixels / 1_000_000
        root_pixels = math.sqrt(total_pixels)
        self.crop_size_label.configure(
            text=(
                f"Crop: {width} × {height} px | {megapixels:.2f} MP "
                f"| √px: {root_pixels:.2f}"
            )
        )

    def previous(self, event=None):
        self.current -= 1
        self.current = (self.current + len(self.images)) % len(self.images)
        self.load_imgfile(self.images[self.current])

    def next(self, event=None):
        self.current += 1
        self.current = (self.current + len(self.images)) % len(self.images)
        self.load_imgfile(self.images[self.current])

    def copy_next(self):
        if self.cropper.copy(
            self.input_folder / self.currentName, self.output_folder / self.currentName
        ):
            self.next()

    def resize_next(self):
        if self.cropper.resize(
            self.input_folder / self.currentName, self.output_folder / self.currentName
        ):
            self.next()

    def crop_next(self, event=None):
        if not self.video_frame_available:
            showerror("Video preview unavailable", "This video could not be previewed.")
            return
        try:
            crop_box = self.image_crop_box(strict=True)
        except ValueError as error:
            showerror("Invalid crop settings", str(error))
            return
        multi_crop = bool(self.multi_crop.get())
        if multi_crop:
            # Numbered output (name_1, name_2, ...) so repeated crops of
            # this file never overwrite each other (or a plain crop made
            # with Multi-crop off).
            output_path = next_numbered_output_path(
                self.output_folder, self.currentName
            )
        else:
            output_path = self.output_folder / self.currentName
        if self.cropper.crop(
            self.input_folder / self.currentName,
            output_path,
            crop_box.coords().tolist(),
            source_size=tuple(int(value) for value in self.image_size),
        ):
            if multi_crop:
                # Stay on this file so the user can crop it again; only
                # the Next button (or its keyboard shortcuts) moves on.
                if self.crop_status is not None:
                    self.crop_status.configure(text=f"Saved {output_path.name}")
            else:
                self.next()

    def advance_video_frame(self):
        if not self.current_is_video or not self.video_frame_available:
            return
        next_frame = self.video_frame_number + 10
        try:
            frame = video_support.extract_frame(
                self.input_folder / self.currentName, next_frame
            )
        except video_support.VideoFrameUnavailable:
            self.video_frame_status.configure(text="End of video")
            self.video_frame_button.configure(state=DISABLED)
            return
        except video_support.VideoError as error:
            showerror("Video preview failed", str(error))
            return

        old_size = tuple(int(value) for value in self.image_size)
        self.image_orig = Image.open(BytesIO(frame)).convert("RGB")
        self.image_size = box.Size2D(*self.image_orig.size)
        self.video_frame_number = next_frame
        self.video_frame_status.configure(text=f"Frame {next_frame + 1}")
        if tuple(int(value) for value in self.image_size) != old_size:
            image_box = box.Box2D.scale_down(self.image_size, self.image_area)
            self.mouse_position = (self.image_area / 2).astype(int)
            self.mouse_selection = box.Box2D(
                image_box.offset + image_box.size / 4,
                image_box.size / 2,
            )
        self.update_image_display()
        self.update_selection_box(self.image_label)
        self.update_preview(self.image_label)

    def load_imgfile(self, filename):
        self.currentName = filename
        if self.crop_status is not None:
            self.crop_status.configure(text="")
        fullFilename = os.path.join(self.input_folder, filename)
        logger.info("Loading " + fullFilename)
        self.current_is_video = self.cropper.is_video_file(filename)
        self.video_frame_number = 0
        self.video_frame_available = True

        if self.current_is_video:
            self.video_frame_button.configure(state=NORMAL)
            self.video_frame_status.configure(text="Frame 1")
            try:
                frame = video_support.extract_frame(fullFilename, 0)
                self.image_orig = Image.open(BytesIO(frame)).convert("RGB")
            except video_support.VideoError as error:
                showerror("Video preview failed", str(error))
                self.image_orig = Image.new("RGB", (640, 360), color=(70, 70, 70))
                self.video_frame_available = False
                self.video_frame_button.configure(state=DISABLED)
                self.video_frame_status.configure(text="Preview unavailable")
        else:
            self.video_frame_button.configure(state=DISABLED)
            self.video_frame_status.configure(text="")
            self.image_orig = Image.open(fullFilename)

        self.crop_button.configure(
            state=NORMAL if self.video_frame_available else DISABLED
        )
        self.resize_button.configure(
            state=NORMAL if self.video_frame_available else DISABLED
        )
        self.image_size = box.Size2D(self.image_orig.size[0], self.image_orig.size[1])
        logger.info(
            "Media is " + str(self.image_size[0]) + "x" + str(self.image_size[1])
        )

        # Initialize the selection for each new image or video.
        image_box = box.Box2D.scale_down(self.image_size, self.image_area)
        self.scroll_crop_width = max(1, int(self.image_size[0] // 2))
        self.inc_scroll_crop()
        self.mouse_position = (self.image_area / 2).astype(int)
        if self.selection_mode.get() == "click-drag":
            self.mouse_selection = box.Box2D(
                image_box.offset + image_box.size / 4,
                image_box.size / 2,
            )
        else:
            self.mouse_selection = self.displayed_crop_box() + image_box

        self.update_image_display()
        self.update_selection_box(self.image_label)
        self.update_preview(self.image_label)

    def update_image_display(self):
        if not self.image_orig:
            return

        image_box = box.Box2D.scale_down(self.image_size, self.image_area)
        if self.configfile.getboolean("gui", "fast_preview"):
            # does NOT create a copy so self.image_orig is the same as self.image
            self.image = self.image_orig.copy()
            self.image.thumbnail(image_box.size, Image.NEAREST)
        else:
            if self.configfile.getboolean("gui", "antialiase_slow_preview"):
                self.image = self.image_orig.resize(image_box.size, Image.LANCZOS)
            else:
                self.image = self.image_orig.copy()
                self.image.thumbnail(image_box.size, Image.NEAREST)
        logger.info("Resized preview")

        self.imagePhoto = ImageTk.PhotoImage(self.image)
        self.image_label.configure(width=self.image_area[0], height=self.image_area[1])
        canva_image = self.image_label.create_image(
            image_box.offset[0], image_box.offset[1], anchor=NW, image=self.imagePhoto
        )
        self.image_label.tag_lower(canva_image)

    def test_fractional_size(self):
        if self.configfile.getboolean("selection", "perfect_pixel_ratio"):
            (w, h) = self.scroll_crop_size()
            if int(h) != h or int(w) != w:
                return False
        return True

    def update_selection_box(self, widget):
        if not self.image or self.image_area[0] == 0:
            return

        image_box = box.Box2D.scale_down(self.image_size, self.image_area)
        crop_box = self.image_crop_box()
        self.update_crop_dimensions(crop_box)
        selection_box = self.displayed_crop_box(crop_box) + image_box
        if self.displayed_crop_rectangle is None:
            self.displayed_crop_rectangle = widget.create_rectangle(
                selection_box.coords().tolist(),
                outline=self.configfile["selection"]["color"],
            )
        else:
            widget.coords(
                self.displayed_crop_rectangle, *selection_box.coords().tolist()
            )

        if self.show_guides.get() == 1:
            verti_bbox = selection_box.copy()
            verti_bbox.offset[0] += verti_bbox.size[0] / 3
            verti_bbox.size[0] /= 3
            verti_bbox = verti_bbox.coords().tolist()
            horiz_bbox = selection_box.copy()
            horiz_bbox.offset[1] += horiz_bbox.size[1] / 3
            horiz_bbox.size[1] /= 3
            horiz_bbox = horiz_bbox.coords().tolist()
            if self.horiz_aux_item is None:
                self.horiz_aux_item = widget.create_rectangle(
                    horiz_bbox, outline=self.configfile["selection"]["color"]
                )
            else:
                widget.coords(self.horiz_aux_item, *horiz_bbox)
            if self.verti_aux_item is None:
                self.verti_aux_item = widget.create_rectangle(
                    verti_bbox, outline=self.configfile["selection"]["color"]
                )
            else:
                widget.coords(self.verti_aux_item, *verti_bbox)
        else:
            if self.horiz_aux_item:
                widget.delete(self.horiz_aux_item)
                self.horiz_aux_item = None
            if self.verti_aux_item:
                widget.delete(self.verti_aux_item)
                self.verti_aux_item = None

    def update_preview(self, widget):
        if not self.image or self.image_area[0] == 0:
            return

        # get a crop for the preview
        if self.configfile.getboolean("gui", "fast_preview"):
            preview = self.image.crop(self.displayed_crop_box().coords().tolist())
        else:
            preview = self.image_orig.crop(self.image_crop_box().coords().tolist())

        # Resize and letterbox
        preview_box = box.Box2D.contain(preview.size, self.preview_area)
        preview = preview.resize(preview_box.size, Image.LANCZOS)
        preview = ImageOps.expand(
            preview, border=tuple(preview_box.offset), fill=(100, 100, 100)
        )
        self.preview = preview

        self.previewPhoto = ImageTk.PhotoImage(self.preview)
        self.preview_label.configure(image=self.previewPhoto)

    def remove_focus(self, event=None):
        self.focus()

    def on_resize(self, event):
        content_height = max(1, self.winfo_height() - self.controls.winfo_height())
        new_display_area = box.Size2D(self.winfo_width(), content_height)
        if np.array_equal(self.display_area, new_display_area):
            return

        # Left/right panel sizes are computed manually based off the entire
        # window size because it was easier than figuring out tkinter. Note that
        # the height for the bottom bar of control buttons is not taken into
        # account.
        logger.info("Resize window {}x{}".format(*new_display_area))
        self.display_area = new_display_area
        self.image_area = self.display_area.copy()
        self.preview_area = self.display_area.copy()
        self.image_area[0] /= 2
        self.preview_area[0] -= self.image_area[0]
        self.update_selection_box(self.image_label)
        self.update_preview(self.image_label)

        # If the input image is huge, updating the display image can be quite
        # slow, so consolidate multiple resizes to a single delayed event.
        if self.delayed_resize_id:
            self.after_cancel(self.delayed_resize_id)
        if self.image_orig:
            self.delayed_resize_id = self.after(1000, self.update_image_display)

    def on_option_changed(self, event, var1, var2):
        self.update_selection_box(self.image_label)
        self.update_preview(self.image_label)

        # Write to the config to so options persist
        def make_bool(x):
            return "True" if x else "False"

        aspect = self.aspect()
        self.configfile["selection"]["aspect_width"] = str(aspect[0])
        self.configfile["selection"]["aspect_height"] = str(aspect[1])
        try:
            self.configfile["cropper"]["resize_width"] = str(
                max(1, int(self.resize_vars[0].get()))
            )
            self.configfile["cropper"]["resize_height"] = str(
                max(1, int(self.resize_vars[1].get()))
            )
        except ValueError:
            pass
        self.configfile["selection"]["perfect_pixel_ratio"] = make_bool(
            self.perfect_pixel_ratio.get() != 0
        )
        self.configfile["selection"]["fixed_aspect"] = make_bool(
            self.fixed_aspect.get() != 0
        )
        divisible_by = self.divisible_by_var.get().strip()
        if not divisible_by or (divisible_by.isdigit() and int(divisible_by) > 0):
            self.configfile["selection"]["divisible_by"] = divisible_by
        self.configfile["selection"]["show_guides"] = make_bool(
            self.show_guides.get() != 0
        )
        self.configfile["cropper"]["resize"] = make_bool(
            self.resize_after_crop.get() != 0
        )
        self.configfile["cropper"]["confirm_overwrite"] = make_bool(
            self.confirm_overwrite.get() != 0
        )
        self.configfile["cropper"]["multi_crop"] = make_bool(self.multi_crop.get() != 0)
        self.configfile["selection"]["mode"] = self.selection_mode.get()

    def inc_scroll_crop(self):
        # Scroll one pixel at a time if shift is pressed. Otherwise skip a few
        if not self.shift_pressed:
            self.scroll_crop_width = min(
                self.image_size[0], int(self.scroll_crop_width * 1.1)
            )
        while self.scroll_crop_width < self.image_size[0]:
            self.scroll_crop_width += 1
            if self.test_fractional_size():
                break
        logger.info("Crop width: {}".format(self.scroll_crop_width))

    def dec_scroll_crop(self):
        # Scroll one pixel at a time if shift is pressed. Otherwise skip a few
        if not self.shift_pressed:
            self.scroll_crop_width = max(1, int(self.scroll_crop_width * 0.9))
        while self.scroll_crop_width > 1:
            self.scroll_crop_width -= 1
            if self.test_fractional_size():
                break
        logger.info("Crop width: {}".format(self.scroll_crop_width))

    def on_mouse_scroll(self, event):
        changed = False
        if event.num == 5 or event.delta < 0:
            self.inc_scroll_crop()
            changed = True
        if event.num == 4 or event.delta > 0:
            self.dec_scroll_crop()
            changed = True
        if changed:
            self.update_selection_box(self.image_label)
            self.update_preview(self.image_label)

    def on_mouse_down(self, event):
        self.remove_focus()

        self.mouse_down_position = box.Size2D(event.x, event.y)
        self.mouse_position = box.Size2D(event.x, event.y)

        self.update_selection_box(event.widget)

    def on_mouse_drag(self, event):
        new_position = box.Size2D(event.x, event.y)
        delta = new_position - self.mouse_position
        self.mouse_position = new_position

        if self.selection_mode.get() == "click-drag":
            zero_area = (
                self.mouse_position[0] == self.mouse_down_position[0]
                or self.mouse_position[1] == self.mouse_down_position[1]
            )
            if self.shift_pressed:
                # Holding shift moves the current selection rather than resizes it
                self.mouse_selection = self.mouse_selection + delta
            elif not zero_area:
                # Note: size may be negative, which preserves the origin corner
                # as the offset
                self.mouse_selection = box.Box2D(
                    self.mouse_down_position,
                    self.mouse_position - self.mouse_down_position,
                )

        self.update_selection_box(event.widget)

    def on_mouse_up(self, event):
        self.update_preview(event.widget)

    def on_shift_press(self, event):
        self.shift_pressed = True

    def on_shift_release(self, event):
        self.shift_pressed = False
