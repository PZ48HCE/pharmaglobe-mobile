import os
import json
import requests
import threading
import webbrowser
from datetime import datetime, date
from PIL import Image as PILImage

# Import Kivy core libraries
from kivy.config import Config
# Force multi-touch emulation off for clean clicks
Config.set('input', 'mouse', 'mouse,disable_multitouch')

from kivy.lang import Builder
from kivy.uix.screenmanager import ScreenManager, Screen
from kivy.uix.widget import Widget
from kivy.properties import StringProperty, ListProperty, BooleanProperty, NumericProperty
from kivy.graphics import Color, Rectangle, Ellipse, Line
from kivy.clock import Clock
Clock.max_iteration = 30
from kivy.metrics import dp

# Import KivyMD components
from kivy.factory import Factory
from kivymd.app import MDApp
from kivymd.uix.card import MDCard
from kivymd.uix.dialog import MDDialog
from kivymd.uix.button import MDRaisedButton, MDIconButton
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.relativelayout import MDRelativeLayout
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.label import MDLabel, MDIcon

# Import backend logic helpers
import med_database as med
import openfda_helper
import barcode_helper
import ai_helper

# Register custom Japanese CJK font to resolve box rendering bugs
from kivy.core.text import LabelBase
try:
    font_path = os.path.join(os.path.dirname(__file__), "NotoSansJP-Regular.otf")
    if os.path.exists(font_path):
        LabelBase.register(
            name="Roboto",
            fn_regular=font_path,
            fn_bold=font_path,
            fn_italic=font_path,
            fn_bolditalic=font_path
        )
        print("Successfully registered Noto Sans JP as the default app font.")
except Exception as e:
    print(f"Error registering custom CJK font: {e}")


from kivy.effects.dampedscroll import DampedScrollEffect
class SmoothScrollEffect(DampedScrollEffect):
    """Custom damped scroll effect with velocity and overscroll clamping for silky native mobile feel."""
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.friction = 0.06
        self.min_velocity = 0.5
        self.edge_damping = 0.25
        self.spring_constant = 2.5
        self.max_history = 5

    def stop(self, val, t=None):
        super().stop(val, t)
        max_vel = dp(2800)
        if self.velocity > max_vel:
            self.velocity = max_vel
        elif self.velocity < -max_vel:
            self.velocity = -max_vel

    def on_value(self, *args):
        scroll_min = self.min
        scroll_max = self.max
        if scroll_min > scroll_max:
            scroll_min, scroll_max = scroll_max, scroll_min
        max_os = dp(70)
        if self.value < scroll_min - max_os:
            self.value = scroll_min - max_os
            self.velocity = 0
        elif self.value > scroll_max + max_os:
            self.value = scroll_max + max_os
            self.velocity = 0
        super().on_value(*args)

Factory.register('SmoothScrollEffect', cls=SmoothScrollEffect)

from kivy.uix.scrollview import ScrollView
from kivy.uix.behaviors import FocusBehavior

class ResponsiveScrollView(ScrollView):
    """
    Custom ScrollView that provides native mobile touch handling:
    - Instant taps/ripples on child cards & buttons (zero scroll_timeout wait).
    - Immediate drag interception starting from anywhere (text, cards, buttons, empty space).
    - Strict single-dispatch grab handling (no double-update velocity corruption).
    - Axis-aware yielding for nested horizontal-in-vertical scroll views.
    - Clean KivyMD ripple cancellation (fade_out) and state reset when dragging begins.
    """
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.scroll_distance = dp(8)

    def _is_x_scrollable(self):
        vp = self._viewport
        return bool(self.do_scroll_x and vp and vp.width > self.width + dp(2))

    def _is_y_scrollable(self):
        vp = self._viewport
        return bool(self.do_scroll_y and vp and vp.height > self.height + dp(2))

    def _cancel_child_grabs(self, touch, child_grabs):
        """Ungrab children and cleanly cancel pressed states and KivyMD ripples."""
        for ref in child_grabs:
            w = ref() if callable(ref) else ref
            if w is None or w is self:
                continue
            try:
                touch.ungrab(w)
            except Exception:
                pass

            if isinstance(w, ResponsiveScrollView):
                c_uid = w._get_uid()
                if c_uid in touch.ud:
                    touch.ud[c_uid]['mode'] = 'yielded'
                if w._touch is touch:
                    w._touch = None
                if w.effect_x:
                    w.effect_x.cancel()
                if w.effect_y:
                    w.effect_y.cancel()

            curr = w
            while curr is not None and curr is not self:
                if hasattr(curr, 'state') and curr.state == 'down':
                    curr.state = 'normal'
                if hasattr(curr, 'fade_out') and getattr(curr, '_doing_ripple', False):
                    try:
                        curr.fade_out()
                    except Exception:
                        pass
                curr = getattr(curr, 'parent', None)

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return False
        if self.disabled:
            return True

        # Let standard ScrollView handle mouse wheel scrolling cleanly
        if 'button' in touch.profile and touch.button.startswith('scroll'):
            return super().on_touch_down(touch)

        if not self._viewport:
            return False

        uid = self._get_uid()
        fling_thresh = dp(120)
        flinging_x = bool(self.do_scroll_x and self.effect_x and abs(self.effect_x.velocity) > fling_thresh)
        flinging_y = bool(self.do_scroll_y and self.effect_y and abs(self.effect_y.velocity) > fling_thresh)

        if flinging_x or flinging_y:
            # Tapping a fast-flinging list stops the fling without accidentally clicking a card
            self._update_effect_bounds()
            if self.do_scroll_x and self.effect_x:
                self.effect_x.velocity = 0
                self._effect_x_start_width = self.width
                self.effect_x.start(touch.x)
            if self.do_scroll_y and self.effect_y:
                self.effect_y.velocity = 0
                self._effect_y_start_height = self.height
                self.effect_y.start(touch.y)
            self._touch = touch
            touch.grab(self)
            touch.ud[uid] = {
                'mode': 'scroll',
                'start_x': touch.x,
                'start_y': touch.y,
                'child_grabs': []
            }
            return True

        before_grabs = set(touch.grab_list)
        self._touch = touch
        touch.grab(self)
        touch.ud[uid] = {
            'mode': 'unknown',
            'start_x': touch.x,
            'start_y': touch.y,
            'child_grabs': []
        }

        # Dispatch immediately to children for zero-latency tap feedback
        touch.push()
        touch.apply_transform_2d(self.to_local)
        super(ScrollView, self).on_touch_down(touch)
        touch.pop()

        # Record every child widget (including nested scroll views & cards) that grabbed this touch
        child_grabs = []
        for ref in touch.grab_list:
            if ref not in before_grabs:
                w = ref() if callable(ref) else ref
                if w is not None and w is not self:
                    child_grabs.append(ref)
        touch.ud[uid]['child_grabs'] = child_grabs
        return True

    def on_touch_move(self, touch):
        uid = self._get_uid()
        ud = touch.ud.get(uid)

        # Pass 1: Tree traversal (touch.grab_current is None) or another widget's grab pass
        if touch.grab_current is not self:
            if ud and ud['mode'] == 'scroll':
                return True
            if self.collide_point(*touch.pos):
                touch.push()
                touch.apply_transform_2d(self.to_local)
                res = super(ScrollView, self).on_touch_move(touch)
                touch.pop()
                return res
            return False

        # Pass 2: Guaranteed grab pass (touch.grab_current is self) - executes EXACTLY once per frame
        if not ud or ud['mode'] == 'yielded':
            return False

        mode = ud['mode']
        if mode == 'unknown':
            dx = abs(touch.x - ud['start_x'])
            dy = abs(touch.y - ud['start_y'])
            thresh = self.scroll_distance

            can_x = self._is_x_scrollable()
            can_y = self._is_y_scrollable()

            if can_y and dy > thresh and (not can_x or dy >= dx):
                mode = 'scroll'
            elif can_x and dx > thresh and (not can_y or dx >= dy):
                mode = 'scroll'
            elif (not can_y and dy > thresh and dy > dx) or (not can_x and dx > thresh and dx > dy):
                # Dragging strictly along an axis this ScrollView doesn't handle -> yield cleanly
                ud['mode'] = 'yielded'
                touch.ungrab(self)
                if self._touch is touch:
                    self._touch = None
                return False

            if mode == 'scroll':
                ud['mode'] = 'scroll'
                self._cancel_child_grabs(touch, ud['child_grabs'])
                self._update_effect_bounds()
                if self.do_scroll_x and self.effect_x:
                    self._effect_x_start_width = self.width
                    self.effect_x.start(touch.x)
                if self.do_scroll_y and self.effect_y:
                    self._effect_y_start_height = self.height
                    self.effect_y.start(touch.y)
                return True
            return False

        if mode == 'scroll':
            if self.do_scroll_x and self.effect_x:
                self.effect_x.update(touch.x)
            if self.do_scroll_y and self.effect_y:
                self.effect_y.update(touch.y)
            return True

        return False

    def on_touch_up(self, touch):
        uid = self._get_uid()
        ud = touch.ud.get(uid)

        # Pass 1: Tree traversal (touch.grab_current is None)
        if touch.grab_current is not self:
            if ud and ud['mode'] == 'scroll':
                return True
            if self.collide_point(*touch.pos):
                touch.push()
                touch.apply_transform_2d(self.to_local)
                res = super(ScrollView, self).on_touch_up(touch)
                touch.pop()
                return res
            return False

        # Pass 2: Grabbed release (touch.grab_current is self)
        touch.ungrab(self)
        if self._touch is touch:
            self._touch = None

        if not ud:
            return False

        if ud['mode'] == 'scroll':
            if self.do_scroll_x and self.effect_x:
                self.effect_x.stop(touch.x)
            if self.do_scroll_y and self.effect_y:
                self.effect_y.stop(touch.y)
            FocusBehavior.ignored_touch.append(touch)
            ev = self._update_effect_bounds_ev
            if ev is None:
                ev = self._update_effect_bounds_ev = Clock.create_trigger(
                    self._update_effect_bounds)
            ev()
            return True

        # Tap completed without scrolling: grabbed child receives its own on_touch_up cleanly
        return False

Factory.register('ResponsiveScrollView', cls=ResponsiveScrollView)


from kivy.uix.image import Image
from kivy.network.urlrequest import UrlRequest
import hashlib

class UAAsyncImage(Image):
    """Custom Image widget that downloads remote images using a custom User-Agent to bypass 403 errors, caching them locally."""
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.allow_stretch = True
        self.keep_ratio = True

    def on_source(self, instance, value):
        if not value:
            return
        if value.startswith("http://") or value.startswith("https://"):
            self.load_remote_image(value)

    def load_remote_image(self, url):
        app = MDApp.get_running_app()
        cache_dir = os.path.join(app.user_data_dir, "image_cache") if app else "image_cache"
        if not os.path.exists(cache_dir):
            try:
                os.makedirs(cache_dir, exist_ok=True)
            except Exception as e:
                print(f"UAAsyncImage: Error creating cache directory: {e}")
            
        url_hash = hashlib.md5(url.encode('utf-8')).hexdigest()
        ext = url.split(".")[-1].split("?")[0]
        if len(ext) > 4 or not ext.isalnum():
            ext = "png"
        cache_path = os.path.join(cache_dir, f"{url_hash}.{ext}")
        
        if os.path.exists(cache_path):
            self.source = cache_path
            return
            
        headers = {
            'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1'
        }
        
        def on_success(req, result):
            try:
                with open(cache_path, "wb") as f:
                    f.write(req.resp_body)
                self.source = cache_path
                self.reload()
            except Exception as e:
                print(f"UAAsyncImage: Error saving cache file: {e}")
                
        def on_failure(req, result):
            print(f"UAAsyncImage: Failed to download image {url} (code {req.resp_status})")
            
        def on_error(req, error):
            print(f"UAAsyncImage: Error downloading image {url}: {error}")
            
        UrlRequest(url, on_success=on_success, on_failure=on_failure, on_error=on_error, req_headers=headers)

Factory.register('UAAsyncImage', cls=UAAsyncImage)


class FlagWidget(Widget):
    country = StringProperty("Global (All)")
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.bind(pos=self.draw_flag, size=self.draw_flag, country=self.draw_flag)
        
    def draw_flag(self, *args):
        self.canvas.before.clear()
        x, y = self.pos
        w, h = self.size
        if w <= 0 or h <= 0:
            return
            
        c = self.country.lower()
        with self.canvas.before:
            if "japan" in c:
                # White flag with red circle
                Color(1, 1, 1, 1)
                Rectangle(pos=(x, y), size=(w, h))
                Color(0.9, 0.1, 0.1, 1)
                r = min(w, h) * 0.55
                Ellipse(pos=(x + (w - r) / 2, y + (h - r) / 2), size=(r, r))
            elif "usa" in c:
                # USA flag representation
                Color(1, 1, 1, 1)
                Rectangle(pos=(x, y), size=(w, h))
                Color(0.9, 0.1, 0.1, 1)
                stripe_h = h / 7
                for i in range(0, 7, 2):
                    Rectangle(pos=(x, y + i * stripe_h), size=(w, stripe_h))
                # Blue canton
                Color(0.1, 0.2, 0.6, 1)
                Rectangle(pos=(x, y + h * 3/7), size=(w * 0.45, h * 4/7))
            elif "france" in c:
                # Blue, White, Red vertical bands
                Color(0.05, 0.15, 0.45, 1)
                Rectangle(pos=(x, y), size=(w/3, h))
                Color(1, 1, 1, 1)
                Rectangle(pos=(x + w/3, y), size=(w/3, h))
                Color(0.9, 0.1, 0.1, 1)
                Rectangle(pos=(x + 2*w/3, y), size=(w/3, h))
            elif "spain" in c:
                # Red, Yellow, Red horizontal bands
                Color(0.9, 0.1, 0.1, 1)
                Rectangle(pos=(x, y), size=(w, h))
                Color(1, 0.8, 0, 1)
                Rectangle(pos=(x, y + h/4), size=(w, h/2))
            elif "germany" in c:
                # Black, Red, Gold horizontal bands
                Color(0.1, 0.1, 0.1, 1)
                Rectangle(pos=(x, y + 2*h/3), size=(w, h/3))
                Color(0.9, 0.1, 0.1, 1)
                Rectangle(pos=(x, y + h/3), size=(w, h/3))
                Color(1, 0.8, 0, 1)
                Rectangle(pos=(x, y), size=(w, h/3))
            elif "south korea" in c or "korea" in c:
                # White background with red/blue taegeuk
                Color(1, 1, 1, 1)
                Rectangle(pos=(x, y), size=(w, h))
                r = min(w, h) * 0.55
                cx = x + w / 2
                cy = y + h / 2
                Color(0.9, 0.1, 0.1, 1)
                Ellipse(pos=(cx - r/2, cy - r/2), size=(r, r), angle_start=0, angle_end=180)
                Color(0.1, 0.2, 0.6, 1)
                Ellipse(pos=(cx - r/2, cy - r/2), size=(r, r), angle_start=180, angle_end=360)
            elif "uk" in c or "united kingdom" in c or "britain" in c:
                # Blue background with red/white cross
                Color(0.1, 0.2, 0.6, 1)
                Rectangle(pos=(x, y), size=(w, h))
                Color(1, 1, 1, 1)
                Rectangle(pos=(x + w*0.4, y), size=(w*0.2, h))
                Rectangle(pos=(x, y + h*0.4), size=(w, h*0.2))
                Color(0.9, 0.1, 0.1, 1)
                Rectangle(pos=(x + w*0.45, y), size=(w*0.1, h))
                Rectangle(pos=(x, y + h*0.45), size=(w, h*0.1))
            elif "india" in c:
                # Saffron, White, Green horizontal bands
                Color(1.0, 0.6, 0.2, 1)
                Rectangle(pos=(x, y + 2*h/3), size=(w, h/3))
                Color(1, 1, 1, 1)
                Rectangle(pos=(x, y + h/3), size=(w, h/3))
                Color(0.15, 0.6, 0.15, 1)
                Rectangle(pos=(x, y), size=(w, h/3))
                Color(0.1, 0.2, 0.6, 1)
                r = h / 4
                Ellipse(pos=(x + (w - r)/2, y + (h - r)/2), size=(r, r))
            else:
                # Global (All): Light blue earth circle
                Color(0.85, 0.93, 1.0, 1.0)
                Rectangle(pos=(x, y), size=(w, h))
                Color(0.1, 0.45, 0.85, 0.7)
                r = min(w, h) * 0.7
                Ellipse(pos=(x + (w - r)/2, y + (h - r)/2), size=(r, r))
                Color(1, 1, 1, 0.5)
                Line(circle=(x + w/2, y + h/2, r/2, 0, 360), width=1)


Factory.register('FlagWidget', cls=FlagWidget)


# ==================== KV INTERFACE DESIGN ====================
# Complete layout declaration in Kivy string language
KV = """
#:import Factory kivy.factory.Factory
<ResponsiveScrollView>:
    effect_cls: Factory.SmoothScrollEffect
    scroll_wheel_distance: dp(40)
    scroll_type: ['content']
    scroll_distance: dp(8)
    always_overscroll: False

<SafeIconButton@MDCard>:
    icon: ""
    icon_color: 0.95, 0.95, 0.98, 1
    icon_size: "24sp"
    size_hint: None, None
    size: dp(40), dp(40)
    radius: [dp(10)]
    md_bg_color: 0, 0, 0, 0
    line_color: 0, 0, 0, 0
    line_width: 1
    elevation: 0
    ripple_behavior: True
    MDIcon:
        icon: root.icon
        theme_text_color: "Custom"
        text_color: root.icon_color
        font_size: root.icon_size
        pos_hint: {"center_x": 0.5, "center_y": 0.5}
        halign: "center"

ScreenManager:
    id: screen_manager

    Screen:
        name: "login_screen"
        MDFloatLayout:
            md_bg_color: 0.96, 0.97, 0.98, 1

            Widget:
                canvas.before:
                    Color:
                        rgba: 1.0, 0.42, 0.36, 0.05
                    Ellipse:
                        pos: dp(-100), dp(100)
                        size: dp(400), dp(400)
                    Color:
                        rgba: 0.0, 0.55, 1.0, 0.04
                    Ellipse:
                        pos: dp(200), dp(-100)
                        size: dp(400), dp(400)

            ResponsiveScrollView:
                do_scroll_x: False
                do_scroll_y: True
                pos_hint: {"center_x": 0.5, "center_y": 0.5}
                size_hint: (1, 1)

                MDBoxLayout:
                    orientation: 'vertical'
                    padding: dp(24)
                    spacing: dp(20)
                    size_hint_y: None
                    height: self.minimum_height
                    pos_hint: {"center_x": 0.5}

                    Widget:
                        size_hint_y: None
                        height: dp(20)

                    MDBoxLayout:
                        orientation: 'vertical'
                        size_hint_y: None
                        height: self.minimum_height
                        spacing: dp(8)
                        pos_hint: {"center_x": 0.5}

                        MDCard:
                            size_hint: (None, None)
                            size: (dp(80), dp(80))
                            radius: [dp(24)] * 4
                            md_bg_color: 1.0, 0.42, 0.36, 0.1
                            line_color: 1.0, 0.42, 0.36, 0.2
                            line_width: 1
                            pos_hint: {"center_x": 0.5}
                            elevation: 0

                            AnchorLayout:
                                anchor_x: "center"
                                anchor_y: "center"
                                MDIcon:
                                    icon: "clover"
                                    theme_text_color: "Custom"
                                    text_color: 0.85, 0.65, 0.13, 1
                                    halign: "center"
                                    font_size: "40sp"

                        MDLabel:
                            text: "PharmaGlobe"
                            font_style: "H4"
                            bold: True
                            halign: "center"
                            theme_text_color: "Custom"
                            text_color: 0.1, 0.1, 0.12, 1
                            size_hint_y: None
                            height: self.texture_size[1]

                        MDLabel:
                            text: "Your Global Travel Health Companion"
                            font_style: "Caption"
                            halign: "center"
                            theme_text_color: "Custom"
                            text_color: 0.5, 0.55, 0.55, 1
                            italic: True
                            size_hint_y: None
                            height: self.texture_size[1]

                    MDCard:
                        orientation: 'vertical'
                        size_hint_y: None
                        height: self.minimum_height
                        padding: dp(20)
                        spacing: dp(14)
                        radius: [24, 24, 24, 24]
                        md_bg_color: 1, 1, 1, 1
                        line_color: 0.9, 0.91, 0.94, 1
                        line_width: 1
                        pos_hint: {"center_x": 0.5}
                        elevation: 2

                        MDLabel:
                            text: "Login / Register"
                            font_style: "Subtitle1"
                            bold: True
                            theme_text_color: "Custom"
                            text_color: 0.1, 0.1, 0.12, 1
                            size_hint_y: None
                            height: self.texture_size[1]

                        MDBoxLayout:
                            size_hint_y: None
                            height: dp(62)
                            spacing: dp(10)

                            MDTextField:
                                id: phone_code
                                text: "+81"
                                hint_text: "Code"
                                size_hint_x: 0.28
                                mode: "rectangle"
                                halign: "center"
                                pos_hint: {"center_y": 0.5}
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1
                                hint_text_color_focus: 0.5, 0.55, 0.55, 1

                            MDTextField:
                                id: phone_input
                                hint_text: "Mobile Number"
                                size_hint_x: 0.72
                                mode: "rectangle"
                                input_filter: "int"
                                pos_hint: {"center_y": 0.5}
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1

                        MDBoxLayout:
                            size_hint_y: None
                            height: dp(56)
                            spacing: dp(10)

                            MDIcon:
                                icon: "airplane"
                                theme_text_color: "Custom"
                                text_color: 1.0, 0.42, 0.36, 1
                                pos_hint: {"center_y": 0.5}
                                size_hint_x: None
                                width: dp(24)

                            MDTextField:
                                id: login_destination_input
                                text: "Japan"
                                hint_text: "Travel Destination"
                                readonly: True
                                mode: "rectangle"
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1
                                on_focus: if self.focus: app.open_login_destination_menu(self)

                        MDBoxLayout:
                            size_hint_y: None
                            height: dp(56)
                            spacing: dp(10)

                            MDIcon:
                                icon: "translate"
                                theme_text_color: "Custom"
                                text_color: 1.0, 0.42, 0.36, 1
                                pos_hint: {"center_y": 0.5}
                                size_hint_x: None
                                width: dp(24)

                            MDTextField:
                                id: login_language_input
                                text: "English"
                                hint_text: "Preferred Language"
                                readonly: True
                                mode: "rectangle"
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1
                                on_focus: if self.focus: app.open_login_language_menu(self)

                        MDRaisedButton:
                            text: "Send OTP & Log In"
                            md_bg_color: 1.0, 0.42, 0.36, 1
                            text_color: 0.08, 0.08, 0.1, 1
                            bold: True
                            size_hint_x: 1
                            height: dp(44)
                            on_release: app.handle_login("mobile", phone_input.text)

                        MDLabel:
                            text: "— OR CONNECT WITH —"
                            halign: "center"
                            theme_text_color: "Custom"
                            text_color: 0.5, 0.55, 0.55, 1
                            font_style: "Caption"
                            size_hint_y: None
                            height: dp(20)

                        MDBoxLayout:
                            orientation: 'horizontal'
                            spacing: dp(14)
                            size_hint_y: None
                            height: dp(48)
                            pos_hint: {"center_x": 0.5}
                            adaptive_width: True

                            MDCard:
                                size_hint: None, None
                                size: dp(48), dp(48)
                                radius: [dp(14)]
                                md_bg_color: 0.94, 0.94, 0.96, 1
                                elevation: 0
                                ripple_behavior: True
                                on_release: app.handle_login("Google")
                                AnchorLayout:
                                    anchor_x: "center"
                                    anchor_y: "center"
                                    MDIcon:
                                        icon: "google"
                                        theme_text_color: "Custom"
                                        text_color: 0.85, 0.25, 0.2, 1
                                        size_hint: None, None
                                        size: dp(24), dp(24)

                            MDCard:
                                size_hint: None, None
                                size: dp(48), dp(48)
                                radius: [dp(14)]
                                md_bg_color: 0.94, 0.94, 0.96, 1
                                elevation: 0
                                ripple_behavior: True
                                on_release: app.handle_login("Facebook")
                                AnchorLayout:
                                    anchor_x: "center"
                                    anchor_y: "center"
                                    MDIcon:
                                        icon: "facebook"
                                        theme_text_color: "Custom"
                                        text_color: 0.2, 0.4, 0.8, 1
                                        size_hint: None, None
                                        size: dp(24), dp(24)

                            MDCard:
                                size_hint: None, None
                                size: dp(48), dp(48)
                                radius: [dp(14)]
                                md_bg_color: 0.94, 0.94, 0.96, 1
                                elevation: 0
                                ripple_behavior: True
                                on_release: app.handle_login("Apple")
                                AnchorLayout:
                                    anchor_x: "center"
                                    anchor_y: "center"
                                    MDIcon:
                                        icon: "apple"
                                        theme_text_color: "Custom"
                                        text_color: 0.1, 0.1, 0.12, 1
                                        size_hint: None, None
                                        size: dp(24), dp(24)

                            MDCard:
                                size_hint: None, None
                                size: dp(48), dp(48)
                                radius: [dp(14)]
                                md_bg_color: 0.94, 0.94, 0.96, 1
                                elevation: 0
                                ripple_behavior: True
                                on_release: app.handle_login("Yahoo")
                                AnchorLayout:
                                    anchor_x: "center"
                                    anchor_y: "center"
                                    MDIcon:
                                        icon: "yahoo"
                                        theme_text_color: "Custom"
                                        text_color: 0.5, 0.2, 0.75, 1
                                        size_hint: None, None
                                        size: dp(24), dp(24)

                    MDTextButton:
                        text: "Continue as Guest"
                        theme_text_color: "Custom"
                        text_color: 1.0, 0.42, 0.36, 1
                        pos_hint: {"center_x": 0.5}
                        font_style: "Button"
                        on_release: app.handle_login("Guest")

                    Widget:
                        size_hint_y: None
                        height: dp(20)

            MDBoxLayout:
                id: login_loader
                orientation: 'vertical'
                pos_hint: {"x": 0, "y": 0}
                size_hint: (1, 1) if self.opacity > 0 else (None, None)
                size: (self.parent.width, self.parent.height) if self.opacity > 0 else (0, 0)
                md_bg_color: 1, 1, 1, 0.9
                spacing: dp(15)
                padding: dp(20)
                opacity: 0
                disabled: True

                Widget:
                    size_hint_y: 0.35

                MDSpinner:
                    size_hint: (None, None)
                    size: (50, 50)
                    pos_hint: {"center_x": 0.5}
                    color: 1.0, 0.42, 0.36, 1
                    active: True

                MDLabel:
                    id: loader_text
                    text: "Connecting to secure servers..."
                    halign: "center"
                    theme_text_color: "Custom"
                    text_color: 1.0, 0.42, 0.36, 1
                    font_style: "Subtitle1"
                    bold: True

                Widget:
                    size_hint_y: 0.35

    Screen:
        name: "register_screen"
        MDFloatLayout:
            md_bg_color: 0.96, 0.97, 0.98, 1

            Widget:
                canvas.before:
                    Color:
                        rgba: 1.0, 0.42, 0.36, 0.05
                    Ellipse:
                        pos: dp(-100), dp(100)
                        size: dp(400), dp(400)
                    Color:
                        rgba: 0.0, 0.55, 1.0, 0.04
                    Ellipse:
                        pos: dp(200), dp(-100)
                        size: dp(400), dp(400)

            ResponsiveScrollView:
                do_scroll_x: False
                do_scroll_y: True
                pos_hint: {"center_x": 0.5, "center_y": 0.5}
                size_hint: (1, 1)

                MDBoxLayout:
                    orientation: 'vertical'
                    padding: dp(24)
                    spacing: dp(14)
                    size_hint_y: None
                    height: self.minimum_height
                    pos_hint: {"center_x": 0.5}

                    MDBoxLayout:
                        orientation: 'horizontal'
                        size_hint_y: None
                        height: dp(48)
                        spacing: dp(10)

                        MDIconButton:
                            icon: "arrow-left"
                            pos_hint: {"center_y": 0.5}
                            on_release:
                                root.transition.direction = "right"
                                root.current = "login_screen"

                        MDLabel:
                            text: "Create Account"
                            font_style: "H5"
                            bold: True
                            theme_text_color: "Custom"
                            text_color: 0.1, 0.1, 0.12, 1
                            pos_hint: {"center_y": 0.5}

                    MDCard:
                        orientation: 'vertical'
                        size_hint_y: None
                        height: self.minimum_height
                        padding: dp(20)
                        spacing: dp(12)
                        radius: [24, 24, 24, 24]
                        md_bg_color: 1, 1, 1, 1
                        line_color: 0.9, 0.91, 0.94, 1
                        line_width: 1
                        pos_hint: {"center_x": 0.5}
                        elevation: 2

                        MDTextField:
                            id: reg_first_name
                            hint_text: "First Name"
                            mode: "rectangle"
                            line_color_focus: 1.0, 0.42, 0.36, 1
                            text_color_focus: 0.1, 0.1, 0.12, 1

                        MDTextField:
                            id: reg_middle_name
                            hint_text: "Middle Name (Optional)"
                            mode: "rectangle"
                            line_color_focus: 1.0, 0.42, 0.36, 1
                            text_color_focus: 0.1, 0.1, 0.12, 1

                        MDTextField:
                            id: reg_surname
                            hint_text: "Surname"
                            mode: "rectangle"
                            line_color_focus: 1.0, 0.42, 0.36, 1
                            text_color_focus: 0.1, 0.1, 0.12, 1

                        MDTextField:
                            id: reg_username
                            hint_text: "Username"
                            mode: "rectangle"
                            line_color_focus: 1.0, 0.42, 0.36, 1
                            text_color_focus: 0.1, 0.1, 0.12, 1

                        MDTextField:
                            id: reg_gmail
                            hint_text: "Gmail / Email Address"
                            mode: "rectangle"
                            line_color_focus: 1.0, 0.42, 0.36, 1
                            text_color_focus: 0.1, 0.1, 0.12, 1

                        MDBoxLayout:
                            size_hint_y: None
                            height: dp(56)
                            spacing: dp(10)

                            MDTextField:
                                id: reg_age
                                hint_text: "Age"
                                input_filter: "int"
                                mode: "rectangle"
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1
                                size_hint_x: 0.3

                            MDTextField:
                                id: reg_dob
                                hint_text: "Date of Birth (YYYY-MM-DD)"
                                mode: "rectangle"
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1
                                size_hint_x: 0.7

                        MDBoxLayout:
                            size_hint_y: None
                            height: dp(56)
                            spacing: dp(10)

                            MDTextField:
                                id: reg_height
                                hint_text: "Height (cm) - Optional"
                                mode: "rectangle"
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1
                                size_hint_x: 0.5

                            MDTextField:
                                id: reg_weight
                                hint_text: "Weight (kg) - Optional"
                                mode: "rectangle"
                                line_color_focus: 1.0, 0.42, 0.36, 1
                                text_color_focus: 0.1, 0.1, 0.12, 1
                                size_hint_x: 0.5

                        MDTextField:
                            id: reg_password
                            hint_text: "New Password"
                            password: True
                            mode: "rectangle"
                            line_color_focus: 1.0, 0.42, 0.36, 1
                            text_color_focus: 0.1, 0.1, 0.12, 1

                        MDTextField:
                            id: reg_confirm_password
                            hint_text: "Confirm Password"
                            password: True
                            mode: "rectangle"
                            line_color_focus: 1.0, 0.42, 0.36, 1
                            text_color_focus: 0.1, 0.1, 0.12, 1

                        MDRaisedButton:
                            text: "Create Account & Login"
                            md_bg_color: 0.0, 0.55, 1.0, 1
                            text_color: 1, 1, 1, 1
                            bold: True
                            size_hint_x: 1
                            height: dp(44)
                            on_release: app.process_new_user_registration()

    Screen:
        name: "main_screen"
        MDFloatLayout:
            md_bg_color: 0.96, 0.97, 0.98, 1

            MDBoxLayout:
                orientation: 'vertical'
                size_hint: 1, 1

                ScreenManager:
                    id: tab_manager
                    size_hint_y: 1

                    Screen:
                        name: "home"
                        MDBoxLayout:
                            orientation: 'vertical'
                            
                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                padding: [dp(12), 0, dp(12), 0]
                                spacing: dp(6)
                                md_bg_color: 0.96, 0.97, 0.98, 1
                                
                                SafeIconButton:
                                    icon: "cog-outline"
                                    icon_color: 0.95, 0.95, 0.98, 1
                                    size_hint: None, None
                                    size: dp(40), dp(40)
                                    pos_hint: {"center_y": 0.5}
                                    on_release: app.switch_tab("my_page")

                                MDCard:
                                    size_hint: None, None
                                    size: dp(92), dp(32)
                                    radius: [dp(8)]
                                    md_bg_color: 0.13, 0.13, 0.16, 1
                                    line_color: 0.85, 0.65, 0.13, 0.4
                                    line_width: 1
                                    elevation: 0
                                    pos_hint: {"center_y": 0.5}
                                    padding: [dp(4), 0, dp(4), 0]
                                    ripple_behavior: True
                                    on_release: app.switch_tab("coupons")
                                    MDBoxLayout:
                                        orientation: 'horizontal'
                                        spacing: dp(4)
                                        MDCard:
                                            size_hint: None, None
                                            size: dp(22), dp(22)
                                            radius: [dp(6)]
                                            md_bg_color: 0.85, 0.65, 0.13, 1.0
                                            pos_hint: {"center_y": 0.5}
                                            elevation: 0
                                            MDLabel:
                                                text: "P"
                                                font_style: "Caption"
                                                bold: True
                                                halign: "center"
                                                valign: "middle"
                                                theme_text_color: "Custom"
                                                text_color: 0.08, 0.08, 0.1, 1
                                        MDLabel:
                                            text: str(app.user_points)
                                            font_style: "Body2"
                                            bold: True
                                            theme_text_color: "Custom"
                                            text_color: 0.95, 0.82, 0.35, 1.0
                                            valign: "middle"

                                Widget:

                                MDLabel:
                                    text: "PharmaGlobe"
                                    font_style: "Subtitle1"
                                    bold: True
                                    halign: "center"
                                    theme_text_color: "Custom"
                                    text_color: 0.85, 0.65, 0.13, 1.0
                                    pos_hint: {"center_y": 0.5}
                                    size_hint_x: None
                                    width: dp(112)

                                Widget:

                                MDFloatLayout:
                                    size_hint: None, None
                                    size: dp(40), dp(40)
                                    pos_hint: {"center_y": 0.5}
                                    SafeIconButton:
                                        icon: "bell-outline"
                                        icon_color: 0.95, 0.95, 0.98, 1
                                        pos_hint: {"center_x": 0.5, "center_y": 0.5}
                                        on_release: app.open_notifications_dialog()
                                    MDCard:
                                        size_hint: None, None
                                        size: dp(16), dp(16)
                                        radius: [dp(8)]
                                        md_bg_color: 0.76, 0.12, 0.18, 1
                                        elevation: 0
                                        opacity: 1 if app.unread_notifications > 0 else 0
                                        pos_hint: {"center_x": 0.75, "center_y": 0.75}
                                        MDLabel:
                                            text: str(app.unread_notifications)
                                            font_style: "Caption"
                                            font_size: "9sp"
                                            bold: True
                                            halign: "center"
                                            valign: "middle"
                                            theme_text_color: "Custom"
                                            text_color: 1, 1, 1, 1

                                MDCard:
                                    size_hint: None, None
                                    size: dp(36), dp(36)
                                    radius: [dp(10)]
                                    md_bg_color: 0.85, 0.65, 0.13, 0.16
                                    line_color: 0.85, 0.65, 0.13, 0.5
                                    line_width: 1
                                    elevation: 0
                                    pos_hint: {"center_y": 0.5}
                                    ripple_behavior: True
                                    on_release: app.switch_tab("my_page")
                                    AnchorLayout:
                                        anchor_x: "center"
                                        anchor_y: "center"
                                        MDIcon:
                                            icon: "clover"
                                            theme_text_color: "Custom"
                                            text_color: 0.85, 0.65, 0.13, 1
                                            font_size: "20sp"
                                            halign: "center"

                            ResponsiveScrollView:
                                id: home_scroll
                                do_scroll_x: False
                                MDBoxLayout:
                                    orientation: 'vertical'
                                    padding: dp(16)
                                    spacing: dp(18)
                                    size_hint_y: None
                                    height: self.minimum_height

                                    MDCard:
                                        size_hint_y: None
                                        height: dp(48)
                                        radius: [dp(14)]
                                        md_bg_color: 1, 1, 1, 1
                                        line_color: 0.9, 0.91, 0.94, 1
                                        elevation: 1
                                        padding: [dp(16), 0, dp(16), 0]
                                        ripple_behavior: True
                                        on_release: app.switch_to_search_tab_with_focus()
                                        MDBoxLayout:
                                            orientation: 'horizontal'
                                            spacing: dp(10)
                                            MDIcon:
                                                icon: "magnify"
                                                theme_text_color: "Custom"
                                                text_color: 0.5, 0.55, 0.55, 1
                                                pos_hint: {"center_y": 0.5}
                                            MDLabel:
                                                text: "Search by product name, ingredient, symptom..."
                                                theme_text_color: "Custom"
                                                text_color: 0.65, 0.65, 0.75, 1
                                                font_style: "Body2"
                                                valign: "middle"

                                    MDCard:
                                        orientation: 'vertical'
                                        size_hint_y: None
                                        height: dp(190)
                                        radius: [dp(20)]
                                        md_bg_color: 1, 1, 1, 1
                                        line_color: 0.9, 0.91, 0.94, 1
                                        elevation: 1
                                        padding: [dp(8), dp(12), dp(8), dp(10)]
                                        spacing: dp(10)

                                        MDGridLayout:
                                            cols: 4
                                            rows: 2
                                            spacing: dp(4)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("scanner")
                                                MDIcon:
                                                    icon: "barcode-scan"
                                                    theme_text_color: "Custom"
                                                    text_color: 1.0, 0.42, 0.36, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "Scan"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("chat")
                                                MDIcon:
                                                    icon: "chat-processing"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.0, 0.55, 1.0, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "AI Chat"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("search")
                                                MDIcon:
                                                    icon: "magnify"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.7, 0.4, 0.95, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "Search"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("coupons")
                                                MDIcon:
                                                    icon: "ticket-percent"
                                                    theme_text_color: "Custom"
                                                    text_color: 1.0, 0.6, 0.1, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "Coupons"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("articles")
                                                MDIcon:
                                                    icon: "card-text"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.2, 0.8, 0.2, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "Articles"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("ranking")
                                                MDIcon:
                                                    icon: "trophy"
                                                    theme_text_color: "Custom"
                                                    text_color: 1.0, 0.8, 0.2, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "Ranking"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("wishlist")
                                                MDIcon:
                                                    icon: "bookmark"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.85, 0.25, 0.2, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "Wishlist"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                            MDCard:
                                                orientation: 'vertical'
                                                ripple_behavior: True
                                                elevation: 0
                                                md_bg_color: 0, 0, 0, 0
                                                on_release: app.switch_tab("my_page")
                                                MDIcon:
                                                    icon: "cog"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.5, 0.55, 0.55, 1
                                                    font_size: "24sp"
                                                    pos_hint: {"center_x": 0.5}
                                                    halign: "center"
                                                MDLabel:
                                                    text: "Settings"
                                                    font_style: "Caption"
                                                    halign: "center"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.1, 0.1, 0.12, 1
                                                    size_hint_y: None
                                                    height: dp(16)

                                        MDBoxLayout:
                                            size_hint_y: None
                                            height: dp(10)
                                            pos_hint: {"center_x": 0.5}
                                            adaptive_width: True
                                            spacing: dp(6)
                                            MDCard:
                                                size_hint: None, None
                                                size: dp(12), dp(4)
                                                radius: [dp(1)]
                                                md_bg_color: 1.0, 0.42, 0.36, 1
                                                elevation: 0
                                            MDCard:
                                                size_hint: None, None
                                                size: dp(4), dp(4)
                                                radius: [dp(1)]
                                                md_bg_color: 0.8, 0.8, 0.8, 1
                                                elevation: 0

                                    MDCard:
                                        orientation: 'horizontal'
                                        size_hint_y: None
                                        height: dp(140)
                                        radius: [dp(20)]
                                        md_bg_color: 0.16, 0.11, 0.13, 1
                                        line_color: 0.85, 0.65, 0.13, 0.45
                                        line_width: 1
                                        elevation: 0
                                        padding: dp(14)
                                        spacing: dp(10)

                                        MDBoxLayout:
                                            orientation: 'vertical'
                                            spacing: dp(3)
                                            size_hint_x: 0.65

                                            MDLabel:
                                                text: "LUCKY CLOVER ROULETTE"
                                                font_style: "Overline"
                                                bold: True
                                                theme_text_color: "Custom"
                                                text_color: 0.85, 0.65, 0.13, 1

                                            MDLabel:
                                                text: "Up to 3 spins a day!"
                                                font_style: "Subtitle2"
                                                bold: True
                                                theme_text_color: "Custom"
                                                text_color: 0.95, 0.95, 0.98, 1

                                            MDLabel:
                                                text: "Spin the Grimoire wheel for points!"
                                                font_style: "Caption"
                                                theme_text_color: "Custom"
                                                text_color: 0.72, 0.72, 0.78, 1

                                            Widget:

                                            MDRaisedButton:
                                                text: "Spin Now"
                                                md_bg_color: 0.85, 0.65, 0.13, 1
                                                text_color: 0.08, 0.08, 0.1, 1
                                                font_style: "Button"
                                                bold: True
                                                size_hint_y: None
                                                height: dp(32)
                                                on_release: app.spin_roulette()

                                        MDCard:
                                            size_hint: None, None
                                            size: dp(84), dp(84)
                                            radius: [dp(22)]
                                            md_bg_color: 0.85, 0.65, 0.13, 0.15
                                            line_color: 0.85, 0.65, 0.13, 0.35
                                            line_width: 1
                                            elevation: 0
                                            pos_hint: {"center_y": 0.5}
                                            AnchorLayout:
                                                anchor_x: "center"
                                                anchor_y: "center"
                                                MDIcon:
                                                    icon: "clover"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.85, 0.65, 0.13, 1
                                                    font_size: "42sp"
                                                    halign: "center"

                                    MDCard:
                                        orientation: 'horizontal'
                                        size_hint_y: None
                                        height: dp(100)
                                        radius: [dp(20)]
                                        md_bg_color: 0.12, 0.13, 0.18, 1
                                        line_color: 0.76, 0.12, 0.18, 0.45
                                        line_width: 1
                                        elevation: 0
                                        padding: dp(14)
                                        spacing: dp(10)
                                        ripple_behavior: True
                                        on_release: app.play_game()

                                        MDBoxLayout:
                                            orientation: 'vertical'
                                            spacing: dp(4)
                                            size_hint_x: 0.72

                                            MDLabel:
                                                text: "Earn points by playing mini-games!"
                                                font_style: "Subtitle2"
                                                bold: True
                                                theme_text_color: "Custom"
                                                text_color: 0.95, 0.95, 0.98, 1

                                            MDLabel:
                                                text: "Play Tic-Tac-Toe & Medical Memory Match"
                                                font_style: "Caption"
                                                theme_text_color: "Custom"
                                                text_color: 0.7, 0.72, 0.78, 1

                                            Widget:

                                            MDLabel:
                                                text: "Play Now  >"
                                                theme_text_color: "Custom"
                                                text_color: 0.85, 0.65, 0.13, 1
                                                font_style: "Caption"
                                                bold: True
                                                size_hint_y: None
                                                height: dp(18)

                                        MDCard:
                                            size_hint: None, None
                                            size: dp(54), dp(54)
                                            radius: [dp(16)]
                                            md_bg_color: 0.76, 0.12, 0.18, 0.16
                                            line_color: 0.76, 0.12, 0.18, 0.4
                                            line_width: 1
                                            elevation: 0
                                            pos_hint: {"center_y": 0.5}
                                            AnchorLayout:
                                                anchor_x: "center"
                                                anchor_y: "center"
                                                MDIcon:
                                                    icon: "controller-classic"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.92, 0.3, 0.36, 1
                                                    font_size: "28sp"
                                                    halign: "center"

                                    MDLabel:
                                        text: "Recommended for you"
                                        font_style: "Subtitle1"
                                        bold: True
                                        theme_text_color: "Custom"
                                        text_color: 0.1, 0.1, 0.12, 1
                                        size_hint_y: None
                                        height: dp(24)

                                    MDGridLayout:
                                        id: directory_grid
                                        cols: 1
                                        adaptive_height: True
                                        spacing: dp(12)

                    Screen:
                        name: "wishlist"
                        MDBoxLayout:
                            orientation: 'vertical'
                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                padding: [dp(8), 0, dp(8), 0]
                                md_bg_color: 1, 1, 1, 1
                                SafeIconButton:
                                    icon: "arrow-left"
                                    on_release: app.switch_tab(app.wishlist_prev_tab)
                                MDLabel:
                                    text: "Wishlist"
                                    font_style: "H6"
                                    bold: True
                                    halign: "center"
                                SafeIconButton:
                                    icon: "bell-outline"
                                    on_release: app.open_notifications_dialog()
                            
                            ResponsiveScrollView:
                                MDGridLayout:
                                    id: wishlist_grid
                                    cols: 1
                                    adaptive_height: True
                                    spacing: dp(12)
                                    padding: dp(12)

                    Screen:
                        name: "articles"
                        MDBoxLayout:
                            orientation: 'vertical'
                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                padding: [dp(8), 0, dp(8), 0]
                                md_bg_color: 1, 1, 1, 1
                                SafeIconButton:
                                    icon: "home-outline"
                                    on_release: app.switch_tab("home")
                                MDLabel:
                                    text: "Health Articles"
                                    font_style: "H6"
                                    bold: True
                                    halign: "center"
                                SafeIconButton:
                                    icon: "bell-outline"
                                    on_release: app.open_notifications_dialog()
                            
                            ResponsiveScrollView:
                                MDGridLayout:
                                    id: articles_grid
                                    cols: 1
                                    adaptive_height: True
                                    spacing: dp(12)
                                    padding: dp(12)

                    Screen:
                        name: "coupons"
                        MDBoxLayout:
                            orientation: 'vertical'
                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                padding: [dp(8), 0, dp(8), 0]
                                md_bg_color: 1, 1, 1, 1
                                SafeIconButton:
                                    icon: "home-outline"
                                    on_release: app.switch_tab("home")
                                MDLabel:
                                    text: "Redeem Rewards"
                                    font_style: "H6"
                                    bold: True
                                    halign: "center"
                                SafeIconButton:
                                    icon: "bell-outline"
                                    on_release: app.open_notifications_dialog()
                            
                            ResponsiveScrollView:
                                MDGridLayout:
                                    id: coupons_grid
                                    cols: 1
                                    adaptive_height: True
                                    spacing: dp(12)
                                    padding: dp(12)

                    Screen:
                        name: "search"
                        MDBoxLayout:
                            orientation: 'vertical'
                            padding: dp(12)
                            spacing: dp(10)

                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                spacing: dp(10)
                                SafeIconButton:
                                    icon: "home-outline"
                                    on_release: app.switch_tab("home")
                                MDLabel:
                                    text: "Search Medicines"
                                    font_style: "Subtitle1"
                                    bold: True

                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                spacing: dp(10)

                                MDTextField:
                                    id: search_field
                                    hint_text: "Search name, ingredient, symptom..."
                                    mode: "rectangle"
                                    line_color_focus: 1.0, 0.42, 0.36, 1
                                    size_hint_x: 0.8
                                    on_text_validate: app.execute_search()

                                MDCard:
                                    size_hint: None, None
                                    size: dp(48), dp(48)
                                    radius: [dp(14)]
                                    md_bg_color: 1.0, 0.42, 0.36, 1
                                    elevation: 0
                                    ripple_behavior: True
                                    on_release: app.execute_search()
                                    AnchorLayout:
                                        anchor_x: "center"
                                        anchor_y: "center"
                                        MDIcon:
                                            icon: "magnify"
                                            theme_text_color: "Custom"
                                            text_color: 0.08, 0.08, 0.1, 1
                                            halign: "center"

                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(36)
                                spacing: dp(10)
                                MDLabel:
                                    text: "Source:"
                                    theme_text_color: "Secondary"
                                    size_hint_x: 0.25
                                    valign: "middle"
                                MDRaisedButton:
                                    id: search_source_btn
                                    text: "Local Database"
                                    md_bg_color: 0.18, 0.18, 0.22, 1
                                    text_color: 0.95, 0.95, 0.98, 1
                                    size_hint_x: 0.75
                                    on_release: app.toggle_search_source()

                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                orientation: 'vertical'
                                spacing: dp(2)
                                ResponsiveScrollView:
                                    do_scroll_y: False
                                    MDBoxLayout:
                                        id: popular_search_chips
                                        orientation: 'horizontal'
                                        adaptive_width: True
                                        spacing: dp(8)
                                        padding: [dp(2), 0, dp(2), 0]

                            ResponsiveScrollView:
                                do_scroll_y: False
                                size_hint_y: None
                                height: dp(44)
                                MDBoxLayout:
                                    id: country_chips_container
                                    orientation: 'horizontal'
                                    adaptive_width: True
                                    spacing: dp(8)
                                    padding: [dp(2), 0, dp(2), 0]

                            ResponsiveScrollView:
                                do_scroll_y: False
                                size_hint_y: None
                                height: dp(44)
                                MDBoxLayout:
                                    id: category_chips_container
                                    orientation: 'horizontal'
                                    adaptive_width: True
                                    spacing: dp(8)
                                    padding: [dp(2), 0, dp(2), 0]

                            ResponsiveScrollView:
                                MDGridLayout:
                                    id: search_grid
                                    cols: 1
                                    adaptive_height: True
                                    spacing: dp(12)

                    Screen:
                        name: "scanner"
                        MDBoxLayout:
                            orientation: 'vertical'
                            padding: dp(12)
                            spacing: dp(10)

                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                spacing: dp(10)
                                SafeIconButton:
                                    icon: "home-outline"
                                    on_release: app.switch_tab("home")
                                MDLabel:
                                    text: "Barcode Scanner"
                                    font_style: "Subtitle1"
                                    bold: True

                            MDCard:
                                size_hint_y: 0.6
                                md_bg_color: 0, 0, 0, 1
                                radius: [20, 20, 20, 20]
                                padding: dp(5)
                                BoxLayout:
                                    id: camera_container

                            MDBoxLayout:
                                size_hint_y: 0.4
                                orientation: 'vertical'
                                spacing: dp(10)
                                padding: [dp(10), dp(10), dp(10), 0]

                                MDRaisedButton:
                                    text: "Capture Frame & Scan Barcode"
                                    md_bg_color: 0.85, 0.65, 0.13, 1
                                    text_color: 0.08, 0.08, 0.1, 1
                                    bold: True
                                    size_hint_x: 1
                                    on_release: app.capture_and_scan()

                                MDLabel:
                                    text: "— OR ENTER BARCODE MANUALLY —"
                                    halign: "center"
                                    theme_text_color: "Secondary"
                                    font_style: "Caption"

                                MDBoxLayout:
                                    size_hint_y: None
                                    height: dp(56)
                                    spacing: dp(10)

                                    MDTextField:
                                        id: manual_barcode_field
                                        hint_text: "Type UPC/EAN (e.g. 4987306054233)"
                                        mode: "rectangle"
                                        line_color_focus: 0.85, 0.65, 0.13, 1
                                        size_hint_x: 0.8
                                        on_text_validate: app.execute_manual_scan()

                                    MDCard:
                                        size_hint: None, None
                                        size: dp(48), dp(48)
                                        radius: [dp(14)]
                                        md_bg_color: 0.85, 0.65, 0.13, 1
                                        elevation: 0
                                        ripple_behavior: True
                                        on_release: app.execute_manual_scan()
                                        AnchorLayout:
                                            anchor_x: "center"
                                            anchor_y: "center"
                                            MDIcon:
                                                icon: "arrow-right-bold"
                                                theme_text_color: "Custom"
                                                text_color: 0.08, 0.08, 0.1, 1
                                                halign: "center"

                                MDTextButton:
                                    text: "Try Demo Scan (Pabron Gold A)"
                                    theme_text_color: "Custom"
                                    text_color: 0.85, 0.65, 0.13, 1
                                    pos_hint: {"center_x": 0.5}
                                    on_release: app.trigger_demo_barcode()

                    Screen:
                        name: "my_page"
                        MDBoxLayout:
                            orientation: 'vertical'
                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                padding: [dp(8), 0, dp(8), 0]
                                md_bg_color: 1, 1, 1, 1
                                SafeIconButton:
                                    icon: "home-outline"
                                    on_release: app.switch_tab("home")
                                MDLabel:
                                    text: "My Page"
                                    font_style: "H6"
                                    bold: True
                                    halign: "center"
                                SafeIconButton:
                                    icon: "bell-outline"
                                    on_release: app.open_notifications_dialog()

                            ResponsiveScrollView:
                                do_scroll_x: False
                                MDBoxLayout:
                                    orientation: 'vertical'
                                    padding: dp(16)
                                    spacing: dp(16)
                                    size_hint_y: None
                                    height: self.minimum_height

                                    MDBoxLayout:
                                        orientation: 'horizontal'
                                        size_hint_y: None
                                        height: dp(60)
                                        spacing: dp(15)
                                        pos_hint: {"center_x": 0.5}
                                        adaptive_width: True

                                        MDBoxLayout:
                                            orientation: 'horizontal'
                                            spacing: dp(6)
                                            size_hint: None, None
                                            size: dp(90), dp(36)
                                            pos_hint: {"center_y": 0.5}
                                            MDCard:
                                                size_hint: None, None
                                                size: dp(24), dp(18)
                                                radius: [dp(2)]
                                                md_bg_color: 1, 1, 1, 1
                                                line_color: 0.8, 0.8, 0.8, 1
                                                line_width: 1
                                                elevation: 0
                                                pos_hint: {"center_y": 0.5}
                                                FlagWidget:
                                                    country: app.destination_country
                                            MDLabel:
                                                text: app.destination_country
                                                font_style: "Body2"
                                                bold: True
                                                theme_text_color: "Secondary"
                                                valign: "middle"

                                        MDCard:
                                            size_hint: None, None
                                            size: dp(114), dp(36)
                                            radius: [dp(10)]
                                            md_bg_color: 0.13, 0.13, 0.16, 1
                                            line_color: 0.85, 0.65, 0.13, 0.45
                                            line_width: 1
                                            elevation: 0
                                            pos_hint: {"center_y": 0.5}
                                            padding: [dp(8), 0, dp(8), 0]
                                            ripple_behavior: True
                                            on_release: app.switch_tab("coupons")
                                            MDBoxLayout:
                                                orientation: 'horizontal'
                                                spacing: dp(6)
                                                MDCard:
                                                    size_hint: None, None
                                                    size: dp(22), dp(22)
                                                    radius: [dp(6)]
                                                    md_bg_color: 0.85, 0.65, 0.13, 1
                                                    pos_hint: {"center_y": 0.5}
                                                    elevation: 0
                                                    MDLabel:
                                                        text: "P"
                                                        font_style: "Caption"
                                                        bold: True
                                                        halign: "center"
                                                        valign: "middle"
                                                        theme_text_color: "Custom"
                                                        text_color: 0.08, 0.08, 0.1, 1
                                                MDLabel:
                                                    text: str(app.user_points)
                                                    font_style: "Subtitle1"
                                                    bold: True
                                                    theme_text_color: "Custom"
                                                    text_color: 0.95, 0.82, 0.35, 1
                                                    valign: "middle"

                                    MDCard:
                                        orientation: 'horizontal'
                                        size_hint_y: None
                                        height: dp(90)
                                        radius: [dp(16)]
                                        md_bg_color: 0.16, 0.12, 0.18, 1
                                        line_color: 0.85, 0.65, 0.13, 0.4
                                        line_width: 1
                                        elevation: 1
                                        padding: dp(12)
                                        spacing: dp(10)
                                        ripple_behavior: True
                                        on_release: app.show_invite_dialog()
                                        
                                        MDBoxLayout:
                                            orientation: 'vertical'
                                            spacing: dp(2)
                                            size_hint_x: 0.72
                                            MDLabel:
                                                text: "Invite Friends, Get 500 Points!"
                                                font_style: "Subtitle2"
                                                bold: True
                                                theme_text_color: "Custom"
                                                text_color: 0.85, 0.65, 0.13, 1
                                            MDLabel:
                                                text: "Tap to view your referral code & bonus."
                                                font_style: "Caption"
                                                theme_text_color: "Secondary"
                                        MDCard:
                                            size_hint: None, None
                                            size: dp(52), dp(52)
                                            radius: [dp(16)]
                                            md_bg_color: 0.85, 0.65, 0.13, 0.16
                                            line_color: 0.85, 0.65, 0.13, 0.4
                                            line_width: 1
                                            elevation: 0
                                            pos_hint: {"center_y": 0.5}
                                            AnchorLayout:
                                                anchor_x: "center"
                                                anchor_y: "center"
                                                MDIcon:
                                                    icon: "gift-outline"
                                                    theme_text_color: "Custom"
                                                    text_color: 0.85, 0.65, 0.13, 1
                                                    font_size: "28sp"
                                                    halign: "center"

                                    MDCard:
                                        orientation: 'vertical'
                                        size_hint_y: None
                                        height: self.minimum_height
                                        radius: [dp(16)]
                                        md_bg_color: 1, 1, 1, 1
                                        line_color: 0.22, 0.22, 0.26, 1
                                        line_width: 1
                                        elevation: 1
                                        padding: [dp(4), dp(8), dp(4), dp(8)]
                                        spacing: dp(2)

                                        OneLineAvatarIconListItem:
                                            text: "Wishlist"
                                            on_release: app.switch_tab("wishlist")
                                            IconLeftWidget:
                                                icon: "bookmark-outline"
                                                theme_text_color: "Custom"
                                                text_color: 0.85, 0.65, 0.13, 1
                                            IconRightWidget:
                                                icon: "chevron-right"
                                                theme_text_color: "Custom"
                                                text_color: 0.7, 0.7, 0.7, 1

                                        OneLineAvatarIconListItem:
                                            text: "Scan & View History"
                                            on_release: app.show_history_dialog()
                                            IconLeftWidget:
                                                icon: "history"
                                                theme_text_color: "Custom"
                                                text_color: 0.76, 0.12, 0.18, 1
                                            IconRightWidget:
                                                icon: "chevron-right"
                                                theme_text_color: "Custom"
                                                text_color: 0.7, 0.7, 0.7, 1

                                        OneLineAvatarIconListItem:
                                            text: "Gemini AI API Key"
                                            on_release: app.show_key_dialog()
                                            IconLeftWidget:
                                                icon: "key-variant"
                                                theme_text_color: "Custom"
                                                text_color: 0.85, 0.65, 0.13, 1
                                            IconRightWidget:
                                                icon: "chevron-right"
                                                theme_text_color: "Custom"
                                                text_color: 0.7, 0.7, 0.7, 1

                                        OneLineAvatarIconListItem:
                                            text: "Redeem Points & Vouchers"
                                            on_release: app.switch_tab("coupons")
                                            IconLeftWidget:
                                                icon: "ticket-percent-outline"
                                                theme_text_color: "Custom"
                                                text_color: 0.95, 0.65, 0.15, 1
                                            IconRightWidget:
                                                icon: "chevron-right"
                                                theme_text_color: "Custom"
                                                text_color: 0.7, 0.7, 0.7, 1

                                        OneLineAvatarIconListItem:
                                            text: "System Settings"
                                            on_release: app.show_settings_dialog()
                                            IconLeftWidget:
                                                icon: "cog-outline"
                                                theme_text_color: "Custom"
                                                text_color: 0.7, 0.72, 0.78, 1
                                            IconRightWidget:
                                                icon: "chevron-right"
                                                theme_text_color: "Custom"
                                                text_color: 0.7, 0.7, 0.7, 1

                                    MDCard:
                                        size_hint: (0.7, None)
                                        height: dp(42)
                                        radius: [dp(12)]
                                        md_bg_color: 0.16, 0.11, 0.12, 1
                                        line_color: 0.76, 0.12, 0.18, 0.6
                                        line_width: 1
                                        elevation: 0
                                        pos_hint: {"center_x": 0.5}
                                        ripple_behavior: True
                                        on_release: app.handle_logout()
                                        MDLabel:
                                            text: "Logout"
                                            halign: "center"
                                            valign: "middle"
                                            bold: True
                                            theme_text_color: "Custom"
                                            text_color: 0.92, 0.45, 0.48, 1

                    Screen:
                        name: "chat"
                        MDBoxLayout:
                            orientation: 'vertical'
                            padding: dp(12)
                            spacing: dp(10)

                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                spacing: dp(10)
                                SafeIconButton:
                                    icon: "home-outline"
                                    on_release: app.switch_tab("home")
                                MDRaisedButton:
                                    id: chat_persona_btn
                                    text: "AI Health Consultant"
                                    md_bg_color: 0.18, 0.18, 0.22, 1
                                    text_color: 0.95, 0.95, 0.98, 1
                                    size_hint_x: 0.6
                                    on_release: app.toggle_chat_persona()
                                MDRaisedButton:
                                    text: "Clear"
                                    md_bg_color: 0.76, 0.12, 0.18, 1
                                    text_color: 1, 1, 1, 1
                                    size_hint_x: 0.2
                                    on_release: app.clear_chat()

                            ResponsiveScrollView:
                                id: chat_scroll
                                MDGridLayout:
                                    id: chat_grid
                                    cols: 1
                                    adaptive_height: True
                                    spacing: dp(10)
                                    padding: [0, dp(5), 0, dp(5)]

                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(54)
                                spacing: dp(10)

                                MDTextField:
                                    id: chat_input_field
                                    hint_text: "Type symptom or ask questions..."
                                    mode: "rectangle"
                                    line_color_focus: 1.0, 0.42, 0.36, 1
                                    size_hint_x: 0.8
                                    on_text_validate: app.send_chat_message()

                                MDCard:
                                    size_hint: None, None
                                    size: dp(48), dp(48)
                                    radius: [dp(14)]
                                    md_bg_color: 1.0, 0.42, 0.36, 1
                                    elevation: 0
                                    ripple_behavior: True
                                    on_release: app.send_chat_message()
                                    AnchorLayout:
                                        anchor_x: "center"
                                        anchor_y: "center"
                                        MDIcon:
                                            icon: "send"
                                            theme_text_color: "Custom"
                                            text_color: 0.08, 0.08, 0.1, 1
                                            halign: "center"

                    Screen:
                        name: "ranking"
                        MDBoxLayout:
                            orientation: 'vertical'
                            MDBoxLayout:
                                size_hint_y: None
                                height: dp(56)
                                padding: [dp(8), 0, dp(8), 0]
                                md_bg_color: 1, 1, 1, 1
                                SafeIconButton:
                                    icon: "home-outline"
                                    on_release: app.switch_tab("home")
                                MDLabel:
                                    text: "Scan Ranking"
                                    font_style: "H6"
                                    bold: True
                                    halign: "center"
                                SafeIconButton:
                                    icon: "bell-outline"
                                    on_release: app.open_notifications_dialog()
                            
                            ResponsiveScrollView:
                                size_hint_y: None
                                height: dp(46)
                                do_scroll_y: False
                                MDBoxLayout:
                                    id: ranking_chips_container
                                    orientation: 'horizontal'
                                    adaptive_width: True
                                    spacing: dp(8)
                                    padding: [dp(12), 0, dp(12), 0]

                            ResponsiveScrollView:
                                MDGridLayout:
                                    id: ranking_grid
                                    cols: 1
                                    adaptive_height: True
                                    spacing: dp(12)
                                    padding: dp(12)

                MDFloatLayout:
                    size_hint_y: None
                    height: dp(62)
                    canvas.before:
                        Color:
                            rgba: 0.22, 0.22, 0.26, 1
                        Line:
                            points: 0, self.height, self.width, self.height
                            width: 1

                    MDCard:
                        size_hint: 1, 1
                        radius: [0, 0, 0, 0]
                        md_bg_color: 0.10, 0.10, 0.12, 1
                        elevation: 0

                        MDBoxLayout:
                            orientation: 'horizontal'
                            spacing: dp(2)

                            MDCard:
                                orientation: 'vertical'
                                size_hint_x: 0.2
                                md_bg_color: 0, 0, 0, 0
                                ripple_behavior: True
                                padding: [0, dp(4), 0, dp(4)]
                                on_release: app.switch_tab("home")
                                MDIcon:
                                    icon: "home"
                                    theme_text_color: "Custom"
                                    text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "home" else (0.62, 0.62, 0.68, 1.0)
                                    font_size: "20sp"
                                    pos_hint: {"center_x": 0.5}
                                    halign: "center"
                                MDLabel:
                                    text: "Home"
                                    font_style: "Caption"
                                    font_size: "9sp"
                                    halign: "center"
                                    theme_text_color: "Custom"
                                    text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "home" else (0.62, 0.62, 0.68, 1.0)

                            MDRelativeLayout:
                                size_hint_x: 0.2
                                on_touch_down: if self.collide_point(*args[1].pos): app.switch_tab("articles")
                                MDBoxLayout:
                                    orientation: 'vertical'
                                    pos_hint: {"center_x": 0.5, "center_y": 0.5}
                                    MDIcon:
                                        icon: "card-text"
                                        theme_text_color: "Custom"
                                        text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "articles" else (0.62, 0.62, 0.68, 1.0)
                                        font_size: "20sp"
                                        pos_hint: {"center_x": 0.5}
                                        halign: "center"
                                    MDLabel:
                                        text: "Articles"
                                        font_style: "Caption"
                                        font_size: "9sp"
                                        halign: "center"
                                        theme_text_color: "Custom"
                                        text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "articles" else (0.62, 0.62, 0.68, 1.0)
                                MDCard:
                                    size_hint: None, None
                                    size: dp(16), dp(14)
                                    radius: [dp(6)]
                                    md_bg_color: 0.76, 0.12, 0.18, 1
                                    elevation: 0
                                    pos_hint: {"center_x": 0.68, "center_y": 0.76}
                                    MDLabel:
                                        text: "4"
                                        font_style: "Caption"
                                        font_size: "8sp"
                                        bold: True
                                        halign: "center"
                                        valign: "middle"
                                        theme_text_color: "Custom"
                                        text_color: 1, 1, 1, 1

                            Widget:
                                size_hint_x: 0.2

                            MDRelativeLayout:
                                size_hint_x: 0.2
                                on_touch_down: if self.collide_point(*args[1].pos): app.switch_tab("coupons")
                                MDBoxLayout:
                                    orientation: 'vertical'
                                    pos_hint: {"center_x": 0.5, "center_y": 0.5}
                                    MDIcon:
                                        icon: "ticket-percent"
                                        theme_text_color: "Custom"
                                        text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "coupons" else (0.62, 0.62, 0.68, 1.0)
                                        font_size: "20sp"
                                        pos_hint: {"center_x": 0.5}
                                        halign: "center"
                                    MDLabel:
                                        text: "Coupons"
                                        font_style: "Caption"
                                        font_size: "9sp"
                                        halign: "center"
                                        theme_text_color: "Custom"
                                        text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "coupons" else (0.62, 0.62, 0.68, 1.0)
                                MDCard:
                                    size_hint: None, None
                                    size: dp(24), dp(14)
                                    radius: [dp(5)]
                                    md_bg_color: 0.85, 0.65, 0.13, 1
                                    elevation: 0
                                    pos_hint: {"center_x": 0.72, "center_y": 0.76}
                                    MDLabel:
                                        text: "VIP"
                                        font_style: "Caption"
                                        font_size: "7sp"
                                        bold: True
                                        halign: "center"
                                        valign: "middle"
                                        theme_text_color: "Custom"
                                        text_color: 0.08, 0.08, 0.1, 1

                            MDCard:
                                orientation: 'vertical'
                                size_hint_x: 0.2
                                md_bg_color: 0, 0, 0, 0
                                ripple_behavior: True
                                padding: [0, dp(4), 0, dp(4)]
                                on_release: app.switch_tab("search")
                                MDIcon:
                                    icon: "magnify"
                                    theme_text_color: "Custom"
                                    text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "search" else (0.62, 0.62, 0.68, 1.0)
                                    font_size: "20sp"
                                    pos_hint: {"center_x": 0.5}
                                    halign: "center"
                                MDLabel:
                                    text: "Search"
                                    font_style: "Caption"
                                    font_size: "9sp"
                                    halign: "center"
                                    theme_text_color: "Custom"
                                    text_color: (0.85, 0.65, 0.13, 1.0) if app.active_tab == "search" else (0.62, 0.62, 0.68, 1.0)

                    MDCard:
                        size_hint: None, None
                        size: dp(60), dp(60)
                        radius: [dp(30)]
                        md_bg_color: 0.85, 0.65, 0.13, 1.0
                        line_color: 0.08, 0.08, 0.1, 1
                        line_width: 2
                        elevation: 4
                        pos_hint: {"center_x": 0.5}
                        y: dp(14)
                        ripple_behavior: True
                        on_release: app.switch_tab("scanner")
                        AnchorLayout:
                            anchor_x: "center"
                            anchor_y: "center"
                            MDIcon:
                                icon: "barcode-scan"
                                theme_text_color: "Custom"
                                text_color: 0.08, 0.08, 0.1, 1
                                font_size: "26sp"
                                halign: "center"

    Screen:
        name: "details_screen"
        MDBoxLayout:
            orientation: 'vertical'
            md_bg_color: 0.96, 0.97, 0.98, 1

            MDTopAppBar:
                id: details_toolbar
                title: "Product Details"
                anchor_title: "left"
                elevation: 1
                md_bg_color: 0.10, 0.10, 0.12, 1
                specific_text_color: 0.85, 0.65, 0.13, 1
                left_action_items: [["arrow-left", lambda x: app.go_back_to_main()]]
                right_action_items: [["bookmark-outline", lambda x: app.toggle_current_med_wishlist()]]

            ResponsiveScrollView:
                id: details_scroll
                do_scroll_x: False
                MDBoxLayout:
                    orientation: 'vertical'
                    padding: dp(16)
                    spacing: dp(16)
                    size_hint_y: None
                    height: self.minimum_height

                    MDCard:
                        id: details_image_card
                        size_hint_y: None
                        height: dp(220)
                        radius: [16, 16, 16, 16]
                        md_bg_color: 1, 1, 1, 1
                        line_color: 0.9, 0.91, 0.94, 1
                        line_width: 1
                        padding: dp(8)
                        elevation: 1

                        UAAsyncImage:
                            id: details_image
                            source: ""
                            allow_stretch: True
                            keep_ratio: True

                    MDBoxLayout:
                        orientation: 'vertical'
                        size_hint_y: None
                        height: self.minimum_height
                        spacing: dp(6)

                        MDLabel:
                            id: details_title
                            text: "Product Name"
                            font_style: "H5"
                            theme_text_color: "Custom"
                            text_color: 0.1, 0.1, 0.12, 1
                            bold: True
                            size_hint_y: None
                            height: self.texture_size[1]

                        MDLabel:
                            id: details_subtitle
                            text: "Active Ingredients"
                            font_style: "Subtitle1"
                            theme_text_color: "Custom"
                            text_color: 0.5, 0.55, 0.55, 1
                            italic: True
                            size_hint_y: None
                            height: self.texture_size[1]

                        MDLabel:
                            id: details_meta
                            text: "Category / Location"
                            font_style: "Caption"
                            theme_text_color: "Custom"
                            text_color: 1.0, 0.42, 0.36, 1
                            bold: True
                            size_hint_y: None
                            height: self.texture_size[1]

                        # Language Translator Chips Row
                        ResponsiveScrollView:
                            size_hint_y: None
                            height: dp(38)
                            do_scroll_y: False
                            MDBoxLayout:
                                id: language_chips_container
                                orientation: 'horizontal'
                                adaptive_width: True
                                spacing: dp(8)
                                padding: [0, dp(2), 0, dp(2)]

                    MDSeparator:
                        color: 0.22, 0.22, 0.26, 1

                    MDBoxLayout:
                        id: details_info_container
                        orientation: 'vertical'
                        spacing: dp(14)
                        size_hint_y: None
                        height: self.minimum_height
"""

# ==================== HELPER LAYOUT CLASSES ====================
class NonBlockingCard(MDCard):
    """MDCard subclass cleanly paired with ResponsiveScrollView for drag-safe taps."""
    pass


class CountryChip(NonBlockingCard):
    """Custom chip widget for Location filtering."""
    def __init__(self, text, active=False, on_select=None, **kwargs):
        super().__init__(**kwargs)
        self.text = text
        self.on_select = on_select
        self.active = active
        
        self.orientation = 'horizontal'
        self.size_hint = (None, None)
        self.width = max(dp(85), dp(len(text) * 8 + 28))
        self.height = dp(36)
        self.radius = [dp(16)] * 4
        self.padding = [dp(10), dp(4), dp(10), dp(4)]
        self.elevation = 0
        self.ripple_behavior = True
        
        self.label_widget = MDLabel(
            text=text,
            font_style="Caption",
            bold=True,
            valign="middle",
            halign="center",
            size_hint_y=None,
            height=dp(20),
            pos_hint={"center_y": 0.5}
        )
        self.add_widget(self.label_widget)
        self.update_ui()
        self.bind(on_release=lambda x: self.trigger_select())

    def update_ui(self):
        app = MDApp.get_running_app()
        is_dark = (app.theme_cls.theme_style == "Dark")
        active_color = (0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0)
        
        if self.active:
            self.md_bg_color = active_color
            self.line_color = active_color
            self.label_widget.text_color = (0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1)
            self.label_widget.theme_text_color = "Custom"
        else:
            self.md_bg_color = (0.18, 0.18, 0.2, 0.85) if is_dark else (0.9, 0.92, 0.94, 0.6)
            self.line_color = (0.28, 0.28, 0.32, 0.6) if is_dark else (0.85, 0.87, 0.9, 0.4)
            self.label_widget.text_color = (0.82, 0.82, 0.88, 1.0) if is_dark else (0.35, 0.38, 0.42, 1.0)
            self.label_widget.theme_text_color = "Custom"
            
    def trigger_select(self):
        if self.on_select:
            self.on_select(self.text)


class CategoryChip(NonBlockingCard):
    """Custom chip widget with icon for Category filtering."""
    def __init__(self, text, icon_name, active=False, on_select=None, **kwargs):
        super().__init__(**kwargs)
        self.text = text
        self.icon_name = icon_name
        self.on_select = on_select
        self.active = active
        
        self.orientation = 'horizontal'
        self.size_hint = (None, None)
        self.width = max(dp(110), dp(len(text) * 8 + 48))
        self.height = dp(36)
        self.radius = [dp(16)] * 4
        self.padding = [dp(10), dp(4), dp(10), dp(4)]
        self.spacing = dp(8)
        self.elevation = 0
        self.ripple_behavior = True
        
        self.icon_widget = MDIcon(
            icon=icon_name,
            size_hint=(None, None),
            size=(dp(20), dp(20)),
            pos_hint={"center_y": 0.5},
            font_size="18sp"
        )
        
        self.label_widget = MDLabel(
            text=text,
            font_style="Caption",
            bold=True,
            valign="middle",
            halign="left",
            size_hint_y=None,
            height=dp(20),
            pos_hint={"center_y": 0.5}
        )
        
        self.add_widget(self.icon_widget)
        self.add_widget(self.label_widget)
        self.update_ui()
        self.bind(on_release=lambda x: self.trigger_select())

    def update_ui(self):
        app = MDApp.get_running_app()
        is_dark = (app.theme_cls.theme_style == "Dark")
        active_color = (0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0)
        
        if self.active:
            self.md_bg_color = active_color
            self.line_color = active_color
            fg = (0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1)
            self.icon_widget.text_color = fg
            self.icon_widget.theme_text_color = "Custom"
            self.label_widget.text_color = fg
            self.label_widget.theme_text_color = "Custom"
        else:
            self.md_bg_color = (0.18, 0.18, 0.2, 0.85) if is_dark else (0.9, 0.92, 0.94, 0.6)
            self.line_color = (0.28, 0.28, 0.32, 0.6) if is_dark else (0.85, 0.87, 0.9, 0.4)
            self.icon_widget.text_color = (0.82, 0.82, 0.88, 1.0) if is_dark else (0.35, 0.38, 0.42, 1.0)
            self.icon_widget.theme_text_color = "Custom"
            self.label_widget.text_color = (0.82, 0.82, 0.88, 1.0) if is_dark else (0.35, 0.38, 0.42, 1.0)
            self.label_widget.theme_text_color = "Custom"
            
    def trigger_select(self):
        if self.on_select:
            self.on_select(self.text)


class MobileMedicineCard(NonBlockingCard):
    """Custom card widget for displaying medication summaries with rating stars and medals."""
    def __init__(self, med, rank=None, **kwargs):
        super().__init__(**kwargs)
        self.orientation = 'horizontal'
        self.padding = [dp(12), dp(10), dp(12), dp(10)]
        self.spacing = dp(12)
        self.size_hint_y = None
        self.height = dp(140)
        self.radius = [dp(16), dp(16), dp(16), dp(16)]
        
        app = MDApp.get_running_app()
        is_dark = (app.theme_cls.theme_style == "Dark")
        
        self.md_bg_color = (0.13, 0.13, 0.15, 1) if is_dark else (1.0, 1.0, 1.0, 1.0)
        self.line_color = (0.2, 0.2, 0.22, 1) if is_dark else (0.9, 0.91, 0.94, 1.0)
        self.line_width = 1
        self.ripple_behavior = True
        
        self.bind(on_release=lambda x: MDApp.get_running_app().show_medication_details(med))
        
        name = med.get("name", "Unknown Medicine")
        generic = med.get("generic_name", med.get("active_ingredients", "Not Specified"))
        cat = med.get("category", "General")
        price = med.get("price", "Price varies")
        country = med.get("country", "")
        image_url = med.get("image_url", "")
        
        # 1. Left side: MDRelativeLayout for image and rank medal badge overlay
        img_layout = MDRelativeLayout(size_hint=(None, None), size=(dp(80), dp(90)), pos_hint={"center_y": 0.5})
        
        # Inner Image container
        img_container = MDBoxLayout(size_hint=(1, 1), padding=dp(4))
        if image_url:
            img = UAAsyncImage(
                source=image_url,
                allow_stretch=True,
                keep_ratio=True
            )
            img_container.add_widget(img)
        else:
            icon_name = "medication"
            cat_lower = cat.lower()
            if "pain" in cat_lower:
                icon_name = "pill"
            elif "cold" in cat_lower or "cough" in cat_lower or "flu" in cat_lower:
                icon_name = "thermometer"
            elif "digest" in cat_lower or "stomach" in cat_lower or "acid" in cat_lower:
                icon_name = "bottle-tonic-plus"
            elif "allergy" in cat_lower:
                icon_name = "flower"
                
            primary_color = (0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0)
            primary_bg = (0.85, 0.65, 0.13, 0.15) if is_dark else (1.0, 0.42, 0.36, 0.1)
            primary_line = (0.85, 0.65, 0.13, 0.25) if is_dark else (1.0, 0.42, 0.36, 0.2)
            
            icon_card = MDCard(
                size_hint=(None, None),
                size=(dp(68), dp(68)),
                radius=[dp(20)] * 4,
                md_bg_color=primary_bg,
                line_color=primary_line,
                line_width=1,
                pos_hint={"center_x": 0.5, "center_y": 0.5},
                elevation=0
            )
            
            icon_widget = MDIcon(
                icon=icon_name,
                theme_text_color="Custom",
                text_color=primary_color,
                pos_hint={"center_x": 0.5, "center_y": 0.5},
                halign="center",
                font_size="24sp"
            )
            icon_card.add_widget(icon_widget)
            img_container.add_widget(icon_card)
            
        img_layout.add_widget(img_container)
        
        # Rank badge overlay
        if rank is not None:
            if rank == 1:
                medal_color = (0.95, 0.75, 0.15, 1.0)  # Gold
            elif rank == 2:
                medal_color = (0.72, 0.74, 0.78, 1.0)  # Silver
            elif rank == 3:
                medal_color = (0.8, 0.5, 0.2, 1.0)     # Bronze
            else:
                medal_color = (0.45, 0.48, 0.55, 1.0)  # Steel
                
            medal_badge = MDCard(
                size_hint=(None, None),
                size=(dp(24), dp(24)),
                radius=[dp(6)] * 4,
                md_bg_color=medal_color,
                elevation=1,
                pos_hint={"x": 0, "top": 1}
            )
            medal_badge.add_widget(MDLabel(
                text=str(rank),
                font_style="Caption",
                font_size="10sp",
                bold=True,
                halign="center",
                valign="middle",
                theme_text_color="Custom",
                text_color=(0.08, 0.08, 0.1, 1) if rank <= 2 else (1, 1, 1, 1)
            ))
            img_layout.add_widget(medal_badge)
            
        self.add_widget(img_layout)
        
        # 2. Middle side: text details
        text_layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(2),
            size_hint_y=None,
            pos_hint={"center_y": 0.5}
        )
        text_layout.bind(minimum_height=text_layout.setter('height'))
        
        # Adjust card height dynamically based on text_layout height
        def adjust_card_height(instance, val):
            self.height = max(dp(140), val + dp(24))
        text_layout.bind(height=adjust_card_height)
        
        def update_text_size(instance, val):
            # Ensure loop safety with float precision checks
            if not instance.text_size or abs(instance.text_size[0] - val) > 0.5:
                instance.text_size = (val, None)
        
        header_text = f"{country.upper()}   |   {cat.upper()}" if country else cat.upper()
        primary_color = (0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0)
        text_primary = (0.95, 0.95, 0.98, 1.0) if is_dark else (0.1, 0.1, 0.12, 1.0)
        
        lbl_header = MDLabel(
            text=header_text,
            theme_text_color="Custom",
            text_color=primary_color,
            font_style="Caption",
            bold=True,
            size_hint_y=None,
            height=dp(14)
        )
        text_layout.add_widget(lbl_header)
        
        lbl_name = MDLabel(
            text=name,
            theme_text_color="Custom",
            text_color=text_primary,
            font_style="Subtitle1",
            bold=True,
            adaptive_height=True
        )
        lbl_name.bind(width=update_text_size)
        text_layout.add_widget(lbl_name)
        
        # Sleek single-star rating row (lightweight for 60fps mobile scrolling)
        name_hash = sum(ord(c) for c in name)
        rating = round(4.0 + (name_hash % 11) / 10.0, 1)
        rating_count = (name_hash * 7) % 200 + 15
        text_muted = (0.65, 0.65, 0.7, 1.0) if is_dark else (0.5, 0.55, 0.55, 1.0)

        stars_layout = MDBoxLayout(orientation='horizontal', size_hint=(None, None), size=(dp(145), dp(16)), spacing=dp(4))
        stars_layout.add_widget(MDIcon(
            icon="star",
            theme_text_color="Custom",
            text_color=(1.0, 0.75, 0.1, 1.0),
            font_size="13sp",
            size_hint=(None, None),
            size=(dp(14), dp(14)),
            pos_hint={"center_y": 0.5}
        ))
        stars_layout.add_widget(MDLabel(
            text=f"{rating} ({rating_count} reviews)",
            font_style="Caption",
            font_size="10sp",
            theme_text_color="Custom",
            text_color=text_muted,
            valign="middle",
            halign="left",
            size_hint=(None, None),
            size=(dp(110), dp(16))
        ))
        text_layout.add_widget(stars_layout)
        
        lbl_generic = MDLabel(
            text=f"Active: {generic}",
            theme_text_color="Custom",
            text_color=text_muted,
            font_style="Caption",
            italic=True,
            adaptive_height=True
        )
        lbl_generic.bind(width=update_text_size)
        text_layout.add_widget(lbl_generic)
        
        lbl_price = MDLabel(
            text=f"Price: {price}",
            theme_text_color="Custom",
            text_color=text_primary,
            font_style="Caption",
            adaptive_height=True
        )
        lbl_price.bind(width=update_text_size)
        text_layout.add_widget(lbl_price)
        
        self.add_widget(text_layout)
        
        # 3. Right side: Wishlist Bookmark and Chevron
        right_layout = MDBoxLayout(
            orientation='vertical',
            size_hint=(None, None),
            width=dp(40),
            height=dp(70),
            spacing=dp(10),
            pos_hint={"center_y": 0.5}
        )
        
        is_saved = name in MDApp.get_running_app().saved_items
        self.bookmark_btn = Factory.SafeIconButton(
            icon="bookmark" if is_saved else "bookmark-outline",
            icon_color=primary_color if is_saved else (0.6, 0.65, 0.7, 1.0),
            size_hint=(None, None),
            size=(dp(32), dp(32)),
            radius=[dp(8)] * 4,
            pos_hint={"center_x": 0.5}
        )
        self.bookmark_btn.bind(on_release=lambda x: self.trigger_wishlist(med))
        right_layout.add_widget(self.bookmark_btn)
        
        chevron = MDIcon(
            icon="chevron-right",
            theme_text_color="Custom",
            text_color=(0.6, 0.6, 0.7, 0.8),
            pos_hint={"center_x": 0.5},
            font_size="20sp",
            size_hint=(None, None),
            size=(dp(24), dp(24))
        )
        right_layout.add_widget(chevron)
        self.add_widget(right_layout)

    def on_touch_down(self, touch):
        # Isolate bookmark button taps so toggling wishlist does not also open Details
        if hasattr(self, 'bookmark_btn') and self.bookmark_btn.collide_point(*touch.pos):
            return self.bookmark_btn.on_touch_down(touch)
        return super().on_touch_down(touch)
        
    def trigger_wishlist(self, med):
        MDApp.get_running_app().toggle_wishlist(med)


class ChatBubble(NonBlockingCard):
    """Custom speech bubble card for AI Chat messaging in theme-aware styling."""
    def __init__(self, sender, text, **kwargs):
        super().__init__(**kwargs)
        self.orientation = 'vertical'
        self.padding = dp(12)
        self.spacing = dp(4)
        self.size_hint_y = None
        self.size_hint_x = 0.85
        self.radius = [dp(14)] * 4
        self.elevation = 0
        
        # Check active theme style
        app = MDApp.get_running_app()
        is_dark = (app.theme_cls.theme_style == "Dark")
        
        if sender == "user":
            if is_dark:
                self.md_bg_color = (0.76, 0.12, 0.18, 1.0)  # Crimson Red
                label_color = (1.0, 0.8, 0.8, 0.9)
                text_color = (1.0, 1.0, 1.0, 1.0)
            else:
                self.md_bg_color = (1.0, 0.42, 0.36, 1.0)  # Coral
                label_color = (1.0, 1.0, 1.0, 0.8)
                text_color = (1.0, 1.0, 1.0, 1.0)
            self.pos_hint = {"right": 0.98}
            sender_name = "You"
        else:
            if is_dark:
                self.md_bg_color = (0.18, 0.18, 0.2, 1.0)  # Dark charcoal
                label_color = (0.85, 0.65, 0.13, 1.0)      # Golden Amber
                text_color = (0.95, 0.95, 0.98, 1.0)
            else:
                self.md_bg_color = (0.9, 0.92, 0.94, 1.0)  # Light grey
                label_color = (1.0, 0.42, 0.36, 1.0)
                text_color = (0.1, 0.1, 0.12, 1.0)
            self.pos_hint = {"left": 0.02}
            sender_name = "PharmaGlobe Assistant"
            
        self.add_widget(MDLabel(
            text=sender_name,
            theme_text_color="Custom",
            text_color=label_color,
            font_style="Caption",
            bold=True
        ))
        import re
        from kivy.utils import escape_markup
        safe_txt = escape_markup(str(text))
        safe_txt = re.sub(r'^###\s*(.+)$', r'[b]\1[/b]', safe_txt, flags=re.MULTILINE)
        safe_txt = re.sub(r'\*\*(.+?)\*\*', r'[b]\1[/b]', safe_txt)
        lbl = MDLabel(
            text=safe_txt,
            theme_text_color="Custom",
            text_color=text_color,
            font_style="Body2",
            markup=True,
            size_hint_y=None
        )
        lbl.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
        lbl.bind(texture_size=lambda inst, size: setattr(inst, 'height', size[1]))
        self.add_widget(lbl)
        self.bind(minimum_height=self.setter('height'))


# ==================== MAIN APPLICATION ====================

class PharmaGlobeApp(MDApp):
    # App State properties
    active_tab = StringProperty("home")
    wishlist_prev_tab = StringProperty("home")
    user_points = NumericProperty(1004)
    saved_items = ListProperty([])
    unread_notifications = NumericProperty(0)
    ranking_category = StringProperty("All")

    current_country = StringProperty("Global (All)")
    current_category = StringProperty("All")
    search_source = StringProperty("Local Database")
    chat_persona = StringProperty("AI Health Consultant")
    gemini_key = StringProperty("")
    is_online = BooleanProperty(True)
    current_language = StringProperty("English")
    preferred_language = StringProperty("English")
    home_country = StringProperty("USA")
    destination_country = StringProperty("Global (All)")
    
    # Store chat history arrays in memory
    health_chat_history = ListProperty([])
    dev_chat_history = ListProperty([])

    def _get_state_path(self):
        try:
            data_dir = self.user_data_dir
            os.makedirs(data_dir, exist_ok=True)
            return os.path.join(data_dir, "pharmaglobe_state.json")
        except Exception:
            return os.path.join(os.path.dirname(__file__), ".pharmaglobe_state.json")

    def _load_user_data(self):
        """Loads persisted points, wishlist, history, coupons, preferences, and notifications."""
        default_notifications = [
            {
                "title": "Welcome to PharmaGlobe Black Clover Edition",
                "body": "Scan barcodes, translate OTC labels into 9 languages, and compare equivalents across 8 countries.",
                "time": "Just now",
                "read": False
            },
            {
                "title": "Daily Lucky Clover Roulette Ready",
                "body": "You have 3 daily spins available on the Home tab to earn bonus reward points.",
                "time": "Today",
                "read": False
            },
            {
                "title": "Offline OTC Database Loaded",
                "body": f"{len(med.MEDICINE_DATABASE)} curated medicines across {len(med.get_countries())} countries are ready offline.",
                "time": "Today",
                "read": False
            }
        ]
        self.scan_history = []
        self.redeemed_coupons = []
        self.notifications = default_notifications
        self.roulette_date = str(date.today())
        self.roulette_spins_today = 0
        self.referral_claimed = False
        self.registered_accounts = {}

        path = self._get_state_path()
        if not os.path.exists(path):
            self.unread_notifications = sum(1 for n in self.notifications if not n.get("read"))
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.user_points = int(data.get("user_points", 1004))
            self.saved_items = list(data.get("saved_items", ["Loxonin S (ロキソニンS)", "Pepto-Bismol"]))
            self.scan_history = list(data.get("scan_history", []))
            self.redeemed_coupons = list(data.get("redeemed_coupons", []))
            loaded_notifs = data.get("notifications")
            if isinstance(loaded_notifs, list) and loaded_notifs:
                self.notifications = loaded_notifs
            self.preferred_language = data.get("preferred_language", "English")
            self.home_country = data.get("home_country", "USA")
            self.destination_country = data.get("destination_country", "Global (All)")
            if data.get("gemini_key") and not self.gemini_key:
                self.gemini_key = data.get("gemini_key", "")
            saved_date = data.get("roulette_date", str(date.today()))
            if saved_date == str(date.today()):
                self.roulette_date = saved_date
                self.roulette_spins_today = int(data.get("roulette_spins_today", 0))
            else:
                self.roulette_date = str(date.today())
                self.roulette_spins_today = 0
            self.referral_claimed = bool(data.get("referral_claimed", False))
            if isinstance(data.get("registered_accounts"), dict):
                self.registered_accounts = data["registered_accounts"]
        except Exception as e:
            print(f"[Persistence] Could not load saved state: {e}")

        self.unread_notifications = sum(1 for n in self.notifications if not n.get("read"))

    def _save_user_data(self):
        """Persists user state cleanly to JSON storage."""
        try:
            payload = {
                "user_points": int(self.user_points),
                "saved_items": list(self.saved_items),
                "scan_history": self.scan_history[:50],
                "redeemed_coupons": self.redeemed_coupons[:30],
                "notifications": self.notifications[:30],
                "preferred_language": self.preferred_language,
                "home_country": self.home_country,
                "destination_country": self.destination_country,
                "gemini_key": self.gemini_key,
                "roulette_date": self.roulette_date,
                "roulette_spins_today": int(self.roulette_spins_today),
                "referral_claimed": bool(self.referral_claimed),
                "registered_accounts": self.registered_accounts
            }
            with open(self._get_state_path(), "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[Persistence] Could not save state: {e}")

    def add_notification(self, title, body):
        """Prepends a notification to the feed and updates unread badge."""
        if not hasattr(self, "notifications"):
            self.notifications = []
        self.notifications.insert(0, {
            "title": title,
            "body": body,
            "time": datetime.now().strftime("%H:%M"),
            "read": False
        })
        self.notifications = self.notifications[:30]
        self.unread_notifications = sum(1 for n in self.notifications if not n.get("read"))
        self._save_user_data()

    def open_notifications_dialog(self):
        """Displays the interactive PharmaGlobe notification center and clears unread count."""
        is_dark = (self.theme_cls.theme_style == "Dark")
        for n in getattr(self, "notifications", []):
            n["read"] = True
        self.unread_notifications = 0
        self._save_user_data()

        scroll = ResponsiveScrollView(size_hint_y=None, height=dp(280), do_scroll_x=False)
        content_box = MDBoxLayout(orientation='vertical', spacing=dp(8), size_hint_y=None, padding=[dp(4), dp(4), dp(4), dp(4)])
        content_box.bind(minimum_height=content_box.setter('height'))

        notifs = getattr(self, "notifications", [])
        if not notifs:
            content_box.add_widget(MDLabel(
                text="You are all caught up! No notifications yet.",
                halign="center",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=dp(60)
            ))
        else:
            for item in notifs[:15]:
                ncard = NonBlockingCard(
                    orientation='vertical',
                    size_hint_y=None,
                    padding=dp(10),
                    spacing=dp(4),
                    radius=[dp(10)] * 4,
                    md_bg_color=(0.16, 0.16, 0.2, 1) if is_dark else (0.95, 0.96, 0.98, 1),
                    line_color=(0.85, 0.65, 0.13, 0.35) if is_dark else (0.88, 0.9, 0.94, 1),
                    line_width=1,
                    elevation=0
                )
                ncard.bind(minimum_height=ncard.setter('height'))
                title_lbl = MDLabel(
                    text=f"{item.get('title', 'Update')}  ({item.get('time', '')})",
                    font_style="Subtitle2",
                    bold=True,
                    theme_text_color="Custom",
                    text_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                    size_hint_y=None
                )
                title_lbl.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
                title_lbl.bind(texture_size=lambda inst, sz: setattr(inst, 'height', sz[1]))
                body_lbl = MDLabel(
                    text=item.get("body", ""),
                    font_style="Caption",
                    theme_text_color="Custom",
                    text_color=(0.9, 0.9, 0.94, 1) if is_dark else (0.2, 0.2, 0.25, 1),
                    size_hint_y=None
                )
                body_lbl.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
                body_lbl.bind(texture_size=lambda inst, sz: setattr(inst, 'height', sz[1]))
                ncard.add_widget(title_lbl)
                ncard.add_widget(body_lbl)
                content_box.add_widget(ncard)

        scroll.add_widget(content_box)
        self.notif_dialog = MDDialog(
            title="PharmaGlobe Notifications",
            type="custom",
            content_cls=scroll,
            buttons=[
                MDRaisedButton(
                    text="Close",
                    md_bg_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                    text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
                    on_release=lambda x: self.notif_dialog.dismiss()
                )
            ]
        )
        self.notif_dialog.open()

    def _record_history(self, med_item, source="Viewed"):
        """Records a scanned or viewed product in persistent history."""
        if not med_item or not med_item.get("name"):
            return
        name = med_item.get("name")
        if not hasattr(self, "scan_history"):
            self.scan_history = []
        # Deduplicate and move to top
        self.scan_history = [h for h in self.scan_history if h.get("name") != name]
        self.scan_history.insert(0, {
            "name": name,
            "generic_name": med_item.get("generic_name", ""),
            "country": med_item.get("country", "Global"),
            "category": med_item.get("category", "General"),
            "source": source,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M")
        })
        self.scan_history = self.scan_history[:50]
        self._save_user_data()

    def show_history_dialog(self):
        """Displays recent scan and product view history with tap-to-open support."""
        is_dark = (self.theme_cls.theme_style == "Dark")
        scroll = ResponsiveScrollView(size_hint_y=None, height=dp(280), do_scroll_x=False)
        content_box = MDBoxLayout(orientation='vertical', spacing=dp(8), size_hint_y=None, padding=[dp(4), dp(4), dp(4), dp(4)])
        content_box.bind(minimum_height=content_box.setter('height'))

        history = getattr(self, "scan_history", [])
        if not history:
            content_box.add_widget(MDLabel(
                text="No scan or view history yet.\nScan a barcode or tap any medicine to build your history.",
                halign="center",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=dp(80)
            ))
        else:
            def open_hist_item(item_name):
                self.history_dialog.dismiss()
                matches = med.search_local_medicines(item_name)
                if matches:
                    self.show_medication_details(matches[0])
                else:
                    self.show_dialog("History Item", f"{item_name} was resolved from an online lookup.")

            for h in history[:20]:
                hcard = NonBlockingCard(
                    orientation='horizontal',
                    size_hint_y=None,
                    height=dp(58),
                    padding=[dp(10), dp(6), dp(10), dp(6)],
                    spacing=dp(8),
                    radius=[dp(10)] * 4,
                    md_bg_color=(0.16, 0.16, 0.2, 1) if is_dark else (0.95, 0.96, 0.98, 1),
                    line_color=(0.25, 0.25, 0.3, 1) if is_dark else (0.88, 0.9, 0.94, 1),
                    line_width=1,
                    ripple_behavior=True,
                    on_release=lambda x, nm=h["name"]: open_hist_item(nm)
                )
                info = MDBoxLayout(orientation='vertical', spacing=dp(2))
                info.add_widget(MDLabel(
                    text=h.get("name", "Unknown"),
                    font_style="Subtitle2",
                    bold=True,
                    theme_text_color="Custom",
                    text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                    shorten=True
                ))
                info.add_widget(MDLabel(
                    text=f"{h.get('source', 'Viewed')} | {h.get('country', '')} | {h.get('timestamp', '')}",
                    font_style="Caption",
                    theme_text_color="Custom",
                    text_color=(0.7, 0.72, 0.78, 1) if is_dark else (0.4, 0.45, 0.5, 1),
                    shorten=True
                ))
                hcard.add_widget(info)
                hcard.add_widget(MDIcon(
                    icon="chevron-right",
                    theme_text_color="Custom",
                    text_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                    size_hint_x=None,
                    width=dp(24),
                    pos_hint={"center_y": 0.5}
                ))
                content_box.add_widget(hcard)

        scroll.add_widget(content_box)

        def clear_hist(x):
            self.scan_history = []
            self._save_user_data()
            self.history_dialog.dismiss()
            self.show_dialog("History Cleared", "Your scan and view history has been cleared.")

        buttons = [
            MDRaisedButton(
                text="Close",
                md_bg_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
                on_release=lambda x: self.history_dialog.dismiss()
            )
        ]
        if history:
            buttons.insert(0, MDRaisedButton(
                text="Clear",
                md_bg_color=(0.76, 0.12, 0.18, 1),
                text_color=(1, 1, 1, 1),
                on_release=clear_hist
            ))

        self.history_dialog = MDDialog(
            title="Scan & View History",
            type="custom",
            content_cls=scroll,
            buttons=buttons
        )
        self.history_dialog.open()

    def show_settings_dialog(self):
        """Interactive System Settings for Language, Travel Destination, Home Country, and API Key."""
        is_dark = (self.theme_cls.theme_style == "Dark")
        layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            padding=[dp(4), dp(8), dp(4), dp(8)],
            size_hint_y=None,
            height=dp(240)
        )

        lang_btn = MDRaisedButton(
            text=f"Preferred Language: {self.preferred_language}",
            md_bg_color=(0.18, 0.18, 0.22, 1) if is_dark else (0.9, 0.92, 0.94, 1),
            text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
            size_hint_x=1
        )
        dest_btn = MDRaisedButton(
            text=f"Travel Destination: {self.destination_country}",
            md_bg_color=(0.18, 0.18, 0.22, 1) if is_dark else (0.9, 0.92, 0.94, 1),
            text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
            size_hint_x=1
        )
        home_btn = MDRaisedButton(
            text=f"Home Country (Compare): {self.home_country}",
            md_bg_color=(0.18, 0.18, 0.22, 1) if is_dark else (0.9, 0.92, 0.94, 1),
            text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
            size_hint_x=1
        )
        api_btn = MDRaisedButton(
            text="Configure Gemini AI API Key" + (" (Active)" if self.gemini_key else " (Offline Mode)"),
            md_bg_color=(0.76, 0.12, 0.18, 1),
            text_color=(1, 1, 1, 1),
            size_hint_x=1,
            on_release=lambda x: (self.settings_dialog.dismiss(), self.show_key_dialog())
        )

        def open_lang_picker(btn):
            langs = ["English", "Japanese", "Spanish", "French", "German", "Korean", "Hindi", "Nepali", "Chinese"]
            items = [{
                "viewclass": "OneLineListItem",
                "text": l,
                "on_release": lambda x=l: (
                    setattr(self, "preferred_language", x),
                    setattr(self, "current_language", x),
                    setattr(btn, "text", f"Preferred Language: {x}"),
                    self._save_user_data(),
                    self._settings_menu.dismiss()
                )
            } for l in langs]
            self._settings_menu = MDDropdownMenu(caller=btn, items=items, width_mult=4)
            self._settings_menu.open()

        def open_dest_picker(btn):
            countries = ["Global (All)"] + med.get_countries()
            items = [{
                "viewclass": "OneLineListItem",
                "text": c,
                "on_release": lambda x=c: (
                    setattr(self, "destination_country", x),
                    setattr(self, "current_country", x),
                    setattr(btn, "text", f"Travel Destination: {x}"),
                    self.populate_location_chips(),
                    self.render_directory(),
                    self.execute_search(),
                    self._save_user_data(),
                    self._settings_menu.dismiss()
                )
            } for c in countries]
            self._settings_menu = MDDropdownMenu(caller=btn, items=items, width_mult=4)
            self._settings_menu.open()

        def open_home_picker(btn):
            countries = med.get_countries()
            items = [{
                "viewclass": "OneLineListItem",
                "text": c,
                "on_release": lambda x=c: (
                    setattr(self, "home_country", x),
                    setattr(btn, "text", f"Home Country (Compare): {x}"),
                    self._save_user_data(),
                    self._settings_menu.dismiss()
                )
            } for c in countries]
            self._settings_menu = MDDropdownMenu(caller=btn, items=items, width_mult=4)
            self._settings_menu.open()

        lang_btn.bind(on_release=open_lang_picker)
        dest_btn.bind(on_release=open_dest_picker)
        home_btn.bind(on_release=open_home_picker)

        status_text = "Online (Live FDA / Translate / AI Ready)" if self.is_online else "Offline Mode (Local OTC DB Active)"
        status_lbl = MDLabel(
            text=f"Status: {status_text}\nPharmaGlobe Mobile v1.0.0  |  Black Clover Edition",
            font_style="Caption",
            halign="center",
            theme_text_color="Secondary",
            size_hint_y=None,
            height=dp(36)
        )

        layout.add_widget(lang_btn)
        layout.add_widget(dest_btn)
        layout.add_widget(home_btn)
        layout.add_widget(api_btn)
        layout.add_widget(status_lbl)

        self.settings_dialog = MDDialog(
            title="System Settings",
            type="custom",
            content_cls=layout,
            buttons=[
                MDRaisedButton(
                    text="Done",
                    md_bg_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                    text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
                    on_release=lambda x: self.settings_dialog.dismiss()
                )
            ]
        )
        self.settings_dialog.open()

    def show_invite_dialog(self):
        """Interactive Referral & Invite Friends dialog with claimable bonus points."""
        is_dark = (self.theme_cls.theme_style == "Dark")
        claimed = getattr(self, "referral_claimed", False)

        box = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=dp(120))
        box.add_widget(MDLabel(
            text="Share your PharmaGlobe travel code with friends so they can translate OTC medicines abroad:",
            halign="center",
            font_style="Caption",
            theme_text_color="Secondary"
        ))
        box.add_widget(MDLabel(
            text="PG-CLOVER-500",
            halign="center",
            font_style="H5",
            bold=True,
            theme_text_color="Custom",
            text_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1)
        ))
        box.add_widget(MDLabel(
            text="Referral welcome bonus already claimed!" if claimed else "Tap 'Claim Share Bonus' to collect +500 Points!",
            halign="center",
            font_style="Caption",
            theme_text_color="Custom",
            text_color=(0.7, 0.72, 0.78, 1) if is_dark else (0.3, 0.35, 0.4, 1)
        ))

        def claim_bonus(x):
            if not getattr(self, "referral_claimed", False):
                self.referral_claimed = True
                self.user_points += 500
                self.add_notification("Referral Bonus Claimed", "You earned +500 Points for sharing code PG-CLOVER-500!")
                self._save_user_data()
            self.invite_dialog.dismiss()

        btns = [
            MDRaisedButton(
                text="Close",
                md_bg_color=(0.22, 0.22, 0.26, 1) if is_dark else (0.9, 0.91, 0.94, 1),
                text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                on_release=lambda x: self.invite_dialog.dismiss()
            )
        ]
        if not claimed:
            btns.append(MDRaisedButton(
                text="Claim +500 P",
                md_bg_color=(0.85, 0.65, 0.13, 1),
                text_color=(0.08, 0.08, 0.1, 1),
                on_release=claim_bonus
            ))

        self.invite_dialog = MDDialog(
            title="Invite Friends & Earn Points",
            type="custom",
            content_cls=box,
            buttons=btns
        )
        self.invite_dialog.open()

    def build(self):
        # Configure overall themes for Black Clover (Amber/Gold primary, Red accent, Dark style)
        self.theme_cls.theme_style = "Dark"
        self.theme_cls.primary_palette = "Amber"
        self.theme_cls.accent_palette = "Red"
        
        # Initialize default lists
        self.health_chat_history = [{
            "role": "assistant",
            "content": "Hello! I am your AI Health Consultant. Describe symptoms, ask about health problems, or ask for regional OTC medicine recommendations."
        }]
        self.dev_chat_history = [{
            "role": "assistant",
            "content": "Hello! I am the lead Developer of PharmaGlobe Mobile. I can explain the KivyMD frontend, Buildozer packaging specs, OpenCV scanners, or help you write code."
        }]
        
        # Barcode Auto-scanning State
        self.auto_scan_event = None
        self.is_scanning_frame = False
        self.scan_paused = False
        
        # Populate initial wishlist items so the view feels premium immediately
        self.saved_items = ["Loxonin S (ロキソニンS)", "Pepto-Bismol"]
        
        # Load environment API Key if configured, then restore persisted local user state
        self.gemini_key = ai_helper.get_env_api_key()
        self._load_user_data()
        
        # Schedule network check
        Clock.schedule_once(lambda dt: self.check_connection(), 1)
        Clock.schedule_interval(lambda dt: self.check_connection(), 45)
        
        # Dynamically apply Black Clover dark theme color mappings on the KV layout string
        bc_kv = KV
        # Backgrounds: light-grey/white -> deep midnight black and grimoire charcoal card
        bc_kv = bc_kv.replace("md_bg_color: 0.96, 0.97, 0.98, 1", "md_bg_color: 0.08, 0.08, 0.1, 1")
        bc_kv = bc_kv.replace("md_bg_color: 1, 1, 1, 1", "md_bg_color: 0.13, 0.13, 0.15, 1")
        bc_kv = bc_kv.replace("md_bg_color: 1.0, 1.0, 1.0, 1.0", "md_bg_color: 0.13, 0.13, 0.15, 1.0")
        bc_kv = bc_kv.replace("md_bg_color: 1, 1, 1, 0.9", "md_bg_color: 0.13, 0.13, 0.15, 0.9")
        bc_kv = bc_kv.replace("md_bg_color: 0.94, 0.94, 0.96, 1", "md_bg_color: 0.18, 0.18, 0.2, 1")
        bc_kv = bc_kv.replace("line_color: 0.9, 0.91, 0.94, 1", "line_color: 0.22, 0.22, 0.26, 1")
        
        # Primary highlights: Coral -> Golden Dawn gold
        bc_kv = bc_kv.replace("md_bg_color: 1.0, 0.42, 0.36, 1.0", "md_bg_color: 0.85, 0.65, 0.13, 1.0")
        bc_kv = bc_kv.replace("md_bg_color: 1.0, 0.42, 0.36, 1", "md_bg_color: 0.85, 0.65, 0.13, 1")
        bc_kv = bc_kv.replace("text_color: 1.0, 0.42, 0.36, 1", "text_color: 0.85, 0.65, 0.13, 1")
        bc_kv = bc_kv.replace("text_color: 1.0, 0.42, 0.36, 1.0", "text_color: 0.85, 0.65, 0.13, 1.0")
        bc_kv = bc_kv.replace("line_color_focus: 1.0, 0.42, 0.36, 1", "line_color_focus: 0.85, 0.65, 0.13, 1")
        bc_kv = bc_kv.replace("line_color: 1.0, 0.42, 0.36, 0.2", "line_color: 0.85, 0.65, 0.13, 0.4")
        bc_kv = bc_kv.replace("color: 1.0, 0.42, 0.36, 1", "color: 0.85, 0.65, 0.13, 1")
        bc_kv = bc_kv.replace("rgba: 1.0, 0.42, 0.36, 0.05", "rgba: 0.85, 0.65, 0.13, 0.07")
        bc_kv = bc_kv.replace("rgba: 0.0, 0.55, 1.0, 0.04", "rgba: 0.76, 0.12, 0.18, 0.07")
        bc_kv = bc_kv.replace("md_bg_color: 1.0, 0.42, 0.36, 0.1", "md_bg_color: 0.85, 0.65, 0.13, 0.15")
        
        # Dark text colors: Dark grey -> White/light grey
        bc_kv = bc_kv.replace("text_color: 0.1, 0.1, 0.12, 1", "text_color: 0.95, 0.95, 0.98, 1")
        bc_kv = bc_kv.replace("icon_color: 0.1, 0.1, 0.12, 1", "icon_color: 0.95, 0.95, 0.98, 1")
        bc_kv = bc_kv.replace("text_color_focus: 0.1, 0.1, 0.12, 1", "text_color_focus: 0.95, 0.95, 0.98, 1")
        bc_kv = bc_kv.replace("text_color: 0.1, 0.1, 0.1, 1", "text_color: 0.95, 0.95, 0.98, 1")
        bc_kv = bc_kv.replace("text_color: 0.2, 0.2, 0.2, 1", "text_color: 0.9, 0.9, 0.92, 1")
        bc_kv = bc_kv.replace("text_color: 0.2, 0.2, 0.22, 1", "text_color: 0.9, 0.9, 0.92, 1")
        
        # Muted text colors: Medium grey -> Lighter grey
        bc_kv = bc_kv.replace("text_color: 0.5, 0.55, 0.55, 1", "text_color: 0.68, 0.7, 0.75, 1")
        bc_kv = bc_kv.replace("text_color: 0.3, 0.3, 0.35, 1", "text_color: 0.75, 0.75, 0.8, 1")
        bc_kv = bc_kv.replace("text_color: 0.4, 0.4, 0.45, 1", "text_color: 0.7, 0.7, 0.75, 1")
        
        # Blue accents: Blue -> Crimson Red for anti-magic
        bc_kv = bc_kv.replace("md_bg_color: 0.0, 0.55, 1.0, 1", "md_bg_color: 0.76, 0.12, 0.18, 1")
        bc_kv = bc_kv.replace("text_color: 0.0, 0.55, 1.0, 1", "text_color: 0.76, 0.12, 0.18, 1")
        
        # Load KV layout
        return Builder.load_string(bc_kv)

    def on_start(self):
        # Build country chips, category chips, and popular searches
        self.populate_location_chips()
        self.populate_category_chips()
        self.populate_popular_searches()
        
        # Build displays for initial active views lazily (keeps startup fast and memory low)
        self.render_directory()
        self.render_chat_feed()
        
        # Start status LED animation
        Clock.schedule_interval(self.animate_status_led, 0.6)
        
        # Auto-login hook for testing/debugging
        if os.environ.get("PHARMAGLOBE_AUTO_LOGIN") == "1":
            print("AUTO-LOGIN: Triggering auto guest login...")
            Clock.schedule_once(lambda dt: self.handle_login("Guest"), 0.5)

    # ==================== NAVIGATION & TAB CONTROLLERS ====================
    def switch_tab(self, tab_name):
        if tab_name == "wishlist":
            self.wishlist_prev_tab = self.active_tab
        self.active_tab = tab_name
        self.root.ids.tab_manager.current = tab_name
        
        # Stop camera if leaving scanner, start if entering
        if tab_name == "scanner":
            self.start_camera()
        elif hasattr(self.root, "ids") and "scanner_camera" in self.root.ids:
            self.stop_camera()
                
        # Trigger dynamic rendering of tabs when active
        if tab_name == "wishlist":
            self.render_wishlist()
        elif tab_name == "articles":
            self.render_articles()
        elif tab_name == "coupons":
            self.render_coupons()
        elif tab_name == "ranking":
            self.render_rankings()
        elif tab_name == "search":
            self.execute_search()
        elif tab_name == "home":
            self.render_directory()

    def switch_to_search_tab_with_focus(self):
        self.switch_tab("search")
        def set_focus(dt):
            self.root.ids.search_field.focus = True
        Clock.schedule_once(set_focus, 0.1)

    # ==================== WISHLIST & BOOKMARK SYSTEM ====================
    def toggle_wishlist(self, med):
        med_name = med.get("name")
        if med_name in self.saved_items:
            self.saved_items.remove(med_name)
            self.show_dialog("Wishlist Updated", f"Removed '{med_name}' from your Wishlist.")
        else:
            self.saved_items.append(med_name)
            self.show_dialog("Wishlist Updated", f"Saved '{med_name}' to your Wishlist.")
        self._save_user_data()
            
        # Refresh current active containers to update UI states
        self.render_wishlist()
        self.render_directory()
        self.render_rankings()
        self.execute_search()
        self._sync_details_bookmark_icon()

    def toggle_current_med_wishlist(self):
        if hasattr(self, "current_med") and self.current_med:
            self.toggle_wishlist(self.current_med)

    def _sync_details_bookmark_icon(self):
        if not hasattr(self.root, "ids") or "details_toolbar" not in self.root.ids:
            return
        cur = getattr(self, "current_med", None)
        is_saved = bool(cur and cur.get("name") in self.saved_items)
        icon = "bookmark" if is_saved else "bookmark-outline"
        self.root.ids.details_toolbar.right_action_items = [
            [icon, lambda x: self.toggle_current_med_wishlist()]
        ]

    def render_wishlist(self):
        if not hasattr(self.root, "ids") or "wishlist_grid" not in self.root.ids:
            return
        grid = self.root.ids.wishlist_grid
        grid.clear_widgets()
        
        saved_meds = []
        for name in self.saved_items:
            results = med.search_local_medicines(name)
            if results:
                saved_meds.append(results[0])
                
        if not saved_meds:
            grid.add_widget(MDLabel(
                text="Your wishlist is empty.\nTap the bookmark button on any medicine card to save it.",
                halign="center",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=dp(100)
            ))
            return
            
        for item in saved_meds:
            grid.add_widget(MobileMedicineCard(item))

    # ==================== ARTICLES GENERATOR ====================
    def render_articles(self):
        if not hasattr(self.root, "ids") or "articles_grid" not in self.root.ids:
            return
        grid = self.root.ids.articles_grid
        grid.clear_widgets()
        
        articles = [
            {
                "title": "Top 10 Curated OTC Medicines to Buy in Japan",
                "time": "5 min read",
                "icon": "pill",
                "content": "Japan offers a wide variety of highly effective OTC medications. Popular recommendations include Loxonin S (for pain), Pabron Gold A (for cold/flu), Ohta's Isan (for digestion), and EVE Quick. Make sure to consult the active ingredients and match with equivalents from your home country."
            },
            {
                "title": "Understanding French Pharmacy Symbols & Labels",
                "time": "4 min read",
                "icon": "barcode",
                "content": "In France, pharmacies are easily spotted by their neon green crosses. OTC medicines such as Doliprane (paracetamol) and Spasfon are widely trusted. Keep in mind that dosages are strictly regulated, so read the package inserts or talk to the pharmacist."
            },
            {
                "title": "How to Find Allergy Relievers in South Korea",
                "time": "6 min read",
                "icon": "flower",
                "content": "Allergies can strike anywhere. In South Korea, popular antihistamines like Zyrtec are readily available over the counter. If you have severe symptoms, look for local pharmacies marked with a red 'Yak' symbol."
            },
            {
                "title": "Traveler's Guide to Spanish Pharmacy Terms",
                "time": "3 min read",
                "icon": "translate",
                "content": "When traveling in Spain, knowing a few key terms can help: 'Analgesico' for pain relievers, 'Antigripal' for cold medicines, and 'Fermacia' for pharmacy. Brand names like Gelocatil and Almax are standard OTC options."
            }
        ]
        
        is_dark = (self.theme_cls.theme_style == "Dark")
        for art in articles:
            card = NonBlockingCard(
                orientation='horizontal',
                size_hint_y=None,
                height=dp(80),
                radius=[12, 12, 12, 12],
                padding=dp(12),
                spacing=dp(12),
                md_bg_color=(0.13, 0.13, 0.15, 1) if is_dark else (1, 1, 1, 1),
                line_color=(0.2, 0.2, 0.22, 1) if is_dark else (0.9, 0.91, 0.94, 1.0),
                line_width=1,
                ripple_behavior=True,
                on_release=lambda x, a=art: self.show_dialog(a["title"], a["content"])
            )
            
            icon_box = MDCard(
                size_hint=(None, None),
                size=(dp(44), dp(44)),
                radius=[dp(12)],
                md_bg_color=(0.85, 0.65, 0.13, 0.15) if is_dark else (1.0, 0.42, 0.36, 0.1),
                pos_hint={"center_y": 0.5},
                elevation=0
            )
            icon_box.add_widget(MDIcon(
                icon=art["icon"],
                theme_text_color="Custom",
                text_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                pos_hint={"center_x": 0.5, "center_y": 0.5},
                halign="center"
            ))
            
            text_box = MDBoxLayout(orientation='vertical', spacing=dp(2))
            text_box.add_widget(MDLabel(
                text=art["title"],
                font_style="Subtitle2",
                bold=True,
                theme_text_color="Custom",
                text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1)
            ))
            text_box.add_widget(MDLabel(
                text=art["time"],
                font_style="Caption",
                theme_text_color="Secondary"
            ))
            
            chevron = MDIcon(
                icon="chevron-right",
                theme_text_color="Custom",
                text_color=(0.85, 0.65, 0.13, 1) if is_dark else (0.7, 0.7, 0.7, 1),
                pos_hint={"center_y": 0.5},
                size_hint_x=None,
                width=dp(24)
            )
            
            card.add_widget(icon_box)
            card.add_widget(text_box)
            card.add_widget(chevron)
            grid.add_widget(card)

    # ==================== REWARDS & COUPOUN SYSTEM ====================
    def render_coupons(self):
        if not hasattr(self.root, "ids") or "coupons_grid" not in self.root.ids:
            return
        grid = self.root.ids.coupons_grid
        grid.clear_widgets()
        
        coupons = [
            {"name": "Matsumoto Kiyoshi 10% Off", "points": 200, "desc": "Get a 10% discount on cosmetics, health foods, and supplements."},
            {"name": "Sun Drug 5% OTC Discount", "points": 100, "desc": "Receive a 5% discount on all over-the-counter medicines."},
            {"name": "Duty-Free Shopping Voucher (Y1,000)", "points": 900, "desc": "1,000 Yen discount on tax-free purchases at airport duty-free shops."},
            {"name": "Starbucks Gift Card (Y500)", "points": 500, "desc": "Get a 500 Yen e-gift card for Starbucks locations."}
        ]
        
        is_dark = (self.theme_cls.theme_style == "Dark")
        # Show already-redeemed vouchers at the top if any exist
        redeemed = getattr(self, "redeemed_coupons", [])
        if redeemed:
            grid.add_widget(MDLabel(
                text=f"My Redeemed Vouchers ({len(redeemed)})",
                font_style="Subtitle1",
                bold=True,
                theme_text_color="Custom",
                text_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                size_hint_y=None,
                height=dp(26)
            ))
            for v in redeemed[:5]:
                vcard = NonBlockingCard(
                    orientation='horizontal',
                    size_hint_y=None,
                    height=dp(62),
                    radius=[dp(12)] * 4,
                    padding=[dp(12), dp(8), dp(12), dp(8)],
                    spacing=dp(10),
                    md_bg_color=(0.16, 0.14, 0.11, 1) if is_dark else (0.98, 0.96, 0.92, 1),
                    line_color=(0.85, 0.65, 0.13, 0.55) if is_dark else (0.9, 0.8, 0.6, 1),
                    line_width=1,
                    ripple_behavior=True,
                    on_release=lambda x, item=v: self._show_voucher_barcode_dialog(item["name"], item["code"])
                )
                vinfo = MDBoxLayout(orientation='vertical', spacing=dp(2))
                vinfo.add_widget(MDLabel(
                    text=v.get("name", "Voucher"),
                    font_style="Subtitle2",
                    bold=True,
                    theme_text_color="Custom",
                    text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                    shorten=True
                ))
                vinfo.add_widget(MDLabel(
                    text=f"Code: {v.get('code', '')}  |  Tap to display barcode",
                    font_style="Caption",
                    theme_text_color="Custom",
                    text_color=(0.85, 0.65, 0.13, 1) if is_dark else (0.4, 0.4, 0.45, 1)
                ))
                vcard.add_widget(vinfo)
                vcard.add_widget(MDIcon(
                    icon="barcode",
                    theme_text_color="Custom",
                    text_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1),
                    size_hint_x=None,
                    width=dp(26),
                    pos_hint={"center_y": 0.5}
                ))
                grid.add_widget(vcard)

            grid.add_widget(MDLabel(
                text="Available Rewards",
                font_style="Subtitle1",
                bold=True,
                theme_text_color="Custom",
                text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                size_hint_y=None,
                height=dp(26)
            ))

        for cp in coupons:
            card = NonBlockingCard(
                orientation='vertical',
                size_hint_y=None,
                height=dp(116),
                radius=[dp(12)] * 4,
                padding=dp(12),
                spacing=dp(6),
                md_bg_color=(0.13, 0.13, 0.15, 1) if is_dark else (1, 1, 1, 1),
                line_color=(0.22, 0.22, 0.26, 1) if is_dark else (0.9, 0.91, 0.94, 1.0),
                line_width=1,
                elevation=1
            )
            
            header = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(24))
            header.add_widget(MDLabel(
                text=cp["name"],
                font_style="Subtitle2",
                bold=True,
                theme_text_color="Custom",
                text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1)
            ))
            
            points_badge = MDCard(
                size_hint=(None, None),
                size=(dp(70), dp(22)),
                radius=[dp(8)],
                md_bg_color=(0.76, 0.12, 0.18, 0.2) if is_dark else (0.93, 0.96, 1.0, 1),
                pos_hint={"center_y": 0.5},
                elevation=0
            )
            points_badge.add_widget(MDLabel(
                text=f"{cp['points']} P",
                font_style="Caption",
                bold=True,
                halign="center",
                theme_text_color="Custom",
                text_color=(0.95, 0.45, 0.5, 1) if is_dark else (0.0, 0.55, 1.0, 1)
            ))
            header.add_widget(points_badge)
            
            desc_lbl = MDLabel(
                text=cp["desc"],
                font_style="Caption",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=dp(30)
            )
            
            btn = MDRaisedButton(
                text="Redeem Voucher",
                md_bg_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0),
                text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
                size_hint_y=None,
                height=dp(30),
                pos_hint={"right": 1},
                on_release=lambda x, name=cp["name"], cost=cp["points"]: self.redeem_coupon(name, cost)
            )
            
            card.add_widget(header)
            card.add_widget(desc_lbl)
            card.add_widget(btn)
            grid.add_widget(card)

    def _show_voucher_barcode_dialog(self, name, barcode):
        is_dark = (self.theme_cls.theme_style == "Dark")
        box = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=dp(130))
        box.add_widget(MDLabel(
            text=f"{name}\nShow this barcode at the store cashier:",
            halign="center",
            font_style="Caption",
            theme_text_color="Secondary"
        ))
        box.add_widget(MDLabel(
            text=barcode,
            halign="center",
            font_style="H5",
            bold=True,
            theme_text_color="Custom",
            text_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0)
        ))
        box.add_widget(MDLabel(
            text="||||| | ||| |||| | || |||| | ||",
            halign="center",
            font_style="H4",
            theme_text_color="Custom",
            text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1)
        ))
        dialog = MDDialog(
            title="Reward Voucher",
            type="custom",
            content_cls=box,
            buttons=[MDRaisedButton(
                text="Done",
                md_bg_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0),
                text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
                on_release=lambda x: dialog.dismiss()
            )]
        )
        dialog.open()

    def redeem_coupon(self, name, cost):
        if self.user_points >= cost:
            self.user_points -= cost
            
            import random
            barcode = f"PAYKE-{random.randint(1000, 9999)}-{random.randint(10, 99)}"
            if not hasattr(self, "redeemed_coupons"):
                self.redeemed_coupons = []
            self.redeemed_coupons.insert(0, {
                "name": name,
                "code": barcode,
                "cost": cost,
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M")
            })
            self.add_notification("Voucher Redeemed", f"Redeemed '{name}' ({barcode}) for {cost} Points.")
            self._save_user_data()
            self._show_voucher_barcode_dialog(name, barcode)
            self.render_coupons()
        else:
            self.show_dialog("Insufficient Points", f"You need {cost} Points to redeem this voucher.\nSpin the Lucky Clover Roulette or play mini-games to earn more points!")

    # ==================== LUCKY ROULETTE GAMING ====================
    def spin_roulette(self):
        today_str = str(date.today())
        if getattr(self, "roulette_date", "") != today_str:
            self.roulette_date = today_str
            self.roulette_spins_today = 0

        max_spins = 3
        spins_used = getattr(self, "roulette_spins_today", 0)
        if spins_used >= max_spins:
            self.show_dialog(
                "Daily Spin Limit Reached",
                "You have used all 3 Lucky Clover Roulette spins for today!\nCome back tomorrow or earn more points by playing mini-games."
            )
            return

        self.roulette_spins_today = spins_used + 1
        remaining = max_spins - self.roulette_spins_today
        self._save_user_data()

        is_dark = (self.theme_cls.theme_style == "Dark")
        gold = (0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0)
        crimson = (0.95, 0.35, 0.4, 1.0) if is_dark else (0.0, 0.55, 1.0, 1.0)

        box = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=dp(115))
        
        status_lbl = MDLabel(
            text=f"Spinning the Grimoire Wheel... ({remaining} spins left today)",
            halign="center",
            font_style="Subtitle2",
            bold=True,
            theme_text_color="Custom",
            text_color=gold
        )
        points_lbl = MDLabel(
            text="[b]P 0[/b]",
            halign="center",
            font_style="H4",
            markup=True,
            theme_text_color="Custom",
            text_color=crimson
        )
        box.add_widget(status_lbl)
        box.add_widget(points_lbl)
        
        dialog = MDDialog(
            title="Lucky Clover Roulette",
            type="custom",
            content_cls=box,
            buttons=[]
        )
        dialog.open()
        
        rewards = [15, 50, 100, 500, 10, 25, 200, 30]
        import random
        reward = random.choice(rewards)
        
        def animate_spin(dt):
            current_tick = getattr(animate_spin, 'tick', 0)
            if current_tick < 8:
                points_lbl.text = f"[b]P {random.choice(rewards)}[/b]"
                animate_spin.tick = current_tick + 1
            else:
                Clock.unschedule(animate_spin)
                points_lbl.text = f"[b]P {reward}[/b]"
                status_lbl.text = f"You won {reward} Points! ({remaining} spins left today)"
                self.user_points += reward
                self.add_notification("Lucky Roulette Win", f"You won +{reward} Points on the Lucky Clover Roulette!")
                self._save_user_data()
                
                dialog.buttons = [MDRaisedButton(
                    text="Claim Points",
                    md_bg_color=gold,
                    text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
                    on_release=lambda x: dialog.dismiss()
                )]
                dialog.update_buttons()
                animate_spin.tick = 0
                
        animate_spin.tick = 0
        Clock.schedule_interval(animate_spin, 0.15)

    # ==================== SCAN RANKING GENERATOR ====================
    def select_ranking_filter(self, cat_name):
        self.ranking_category = cat_name
        self.render_rankings()

    def render_rankings(self):
        if not hasattr(self.root, "ids") or "ranking_grid" not in self.root.ids:
            return
        grid = self.root.ids.ranking_grid
        grid.clear_widgets()
        
        # Rebuild selector chips so active highlight always stays synced
        chips_container = self.root.ids.ranking_chips_container
        chips_container.clear_widgets()
        ranking_categories = ["All", "Pain Reliever", "Cold & Flu", "Digestive Health", "Allergy", "First Aid", "Supplements"]
        for rcat in ranking_categories:
            is_active = (rcat == self.ranking_category)
            chip = CountryChip(
                text=rcat,
                active=is_active,
                on_select=lambda val, c=rcat: self.select_ranking_filter(c)
            )
            chips_container.add_widget(chip)

        # Rank medicines dynamically by category (popular curated top items first)
        if self.ranking_category == "All":
            featured_queries = ["Loxonin", "Pabron Gold", "Ohta's Isan", "EVE Quick", "Allegra FX", "Tylenol Extra Strength", "Bufferin A", "Doliprane"]
            results = []
            seen = set()
            for q in featured_queries:
                matches = med.search_local_medicines(q)
                if matches and matches[0]["name"] not in seen:
                    results.append(matches[0])
                    seen.add(matches[0]["name"])
        else:
            results = med.get_medicines_by_filters(category=self.ranking_category)[:10]

        if not results:
            grid.add_widget(MDLabel(
                text=f"No ranked products found in {self.ranking_category}.",
                halign="center",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=dp(80)
            ))
            return

        for idx, item in enumerate(results, start=1):
            grid.add_widget(MobileMedicineCard(item, rank=idx))

    # ==================== AUTHENTICATION CONTROLLERS ====================
    def handle_login(self, method, value=None):
        """Simulates native mobile and social login with credentials and OTP verification."""
        if method == "Google":
            self.show_social_credential_dialog(method)
            return
        elif method in ["Facebook", "Apple", "Yahoo"]:
            self.show_secure_auth_dialog(method)
            return
        elif method == "mobile":
            if not value or not value.strip():
                return
            self.show_mobile_otp_dialog(value)
            return
        elif method == "Guest":
            self.complete_login_flow("Guest")
            return

    def show_secure_auth_dialog(self, provider):
        import webbrowser
        from kivymd.uix.label import MDLabel
        from kivymd.uix.dialog import MDDialog
        from kivymd.uix.button import MDRaisedButton
        from kivy.metrics import dp
        from kivymd.uix.boxlayout import MDBoxLayout
        
        self.social_provider = provider
        
        urls = {
            "Facebook": "https://www.facebook.com/login",
            "Apple": "https://appleid.apple.com",
            "Yahoo": "https://login.yahoo.com"
        }
        url = urls.get(provider, "https://www.google.com")
        
        # Automatically open the login page in the user's browser
        try:
            webbrowser.open(url)
        except Exception as e:
            print(f"Failed to open browser URL: {e}", flush=True)
            
        # Determine brand color
        brand_colors = {
            "Facebook": (0.2, 0.4, 0.8, 1),
            "Apple": (0.1, 0.1, 0.12, 1),
            "Yahoo": (0.5, 0.2, 0.75, 1)
        }
        brand_color = brand_colors.get(provider, (1.0, 0.42, 0.36, 1))
        
        info_label = MDLabel(
            text=(
                f"We have opened {provider}'s official login page in your browser. "
                "Please sign in there to authorize with PharmaGlobe.\n\n"
                "Once completed, return to the app and click the button below to authorize and log in."
            ),
            font_style="Body2",
            theme_text_color="Secondary",
            size_hint_y=None,
            height=dp(100)
        )
        
        layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            padding=[dp(10), dp(10), dp(10), dp(10)],
            size_hint_y=None,
            height=dp(110)
        )
        layout.add_widget(info_label)
        
        self.social_auth_dialog = MDDialog(
            title=f"{provider} Secure Authorization",
            type="custom",
            content_cls=layout,
            buttons=[
                MDRaisedButton(
                    text="Authorize & Login",
                    md_bg_color=brand_color,
                    on_release=lambda x: self.process_secure_auth_login()
                ),
                MDRaisedButton(
                    text="Cancel",
                    on_release=lambda x: self.social_auth_dialog.dismiss()
                )
            ]
        )
        self.social_auth_dialog.open()

    def process_secure_auth_login(self):
        provider = getattr(self, "social_provider", "Facebook")
        self.social_auth_dialog.dismiss()
        
        # Create a mock authenticated email/username based on the provider
        email = f"auth_user@{provider.lower()}.com"
        
        print("\n" + "="*50, flush=True)
        print(f"         🔒 {provider.upper()} AUTHENTICATOR AUTHORIZED SUCCESSFUL 🔒         ", flush=True)
        print("="*50, flush=True)
        print(f"Authorized Email: {email}", flush=True)
        print(f"Status          : Token Verified", flush=True)
        print("="*50 + "\n", flush=True)
        
        # Complete login flow
        self.login_method = provider
        self.login_value = email
        self.complete_login_flow(provider, email)


    def show_social_credential_dialog(self, provider):
        from kivymd.uix.textfield import MDTextField
        from kivymd.uix.label import MDLabel
        
        self.social_provider = provider
        
        self.google_email = MDTextField(
            hint_text=f"{provider} Username or Email Address",
            mode="rectangle",
            size_hint_y=None,
            height=dp(48)
        )
        self.google_pass = MDTextField(
            hint_text="Password",
            password=True,
            mode="rectangle",
            size_hint_y=None,
            height=dp(48)
        )
        self.google_info_label = MDLabel(
            text=f"Login to your {provider} account, or register a new one to log in immediately (no OTP code verification required).",
            font_style="Caption",
            theme_text_color="Secondary",
            size_hint_y=None,
            height=dp(36)
        )
        
        layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            padding=[dp(10), dp(10), dp(10), dp(10)],
            size_hint_y=None,
            height=dp(160)
        )
        layout.add_widget(self.google_email)
        layout.add_widget(self.google_pass)
        layout.add_widget(self.google_info_label)
        
        self.login_cred_dialog = MDDialog(
            title=f"{provider} Login & Register",
            type="custom",
            content_cls=layout,
            buttons=[
                MDRaisedButton(
                    text="Login",
                    md_bg_color=(0.85, 0.65, 0.13, 1),
                    text_color=(0.08, 0.08, 0.1, 1),
                    on_release=lambda x: self.process_social_sign_in()
                ),
                MDRaisedButton(
                    text="Create Account",
                    md_bg_color=(0.76, 0.12, 0.18, 1),
                    text_color=(1, 1, 1, 1),
                    on_release=lambda x: self.process_social_register()
                ),
                MDRaisedButton(
                    text="Cancel",
                    on_release=lambda x: self.login_cred_dialog.dismiss()
                )
            ]
        )
        self.login_cred_dialog.open()

    def process_social_register(self):
        email = self.google_email.text.strip()
        password = self.google_pass.text.strip()
        
        # Dismiss credentials dialog
        self.login_cred_dialog.dismiss()
        
        # Pre-populate register screen fields if user typed something
        if email:
            self.root.ids.reg_gmail.text = email
        if password:
            self.root.ids.reg_password.text = password
            self.root.ids.reg_confirm_password.text = password
            
        # Direct user to the register screen
        self.root.transition.direction = "left"
        self.root.current = "register_screen"

    def process_social_sign_in(self):
        email = self.google_email.text.strip()
        password = self.google_pass.text.strip()
        provider = getattr(self, "social_provider", "Google")
        
        if not email or not password:
            self.google_info_label.text = "Error: Email and password fields cannot be empty!"
            self.google_info_label.theme_text_color = "Error"
            return
            
        if not hasattr(self, 'registered_accounts'):
            self.registered_accounts = {}
            
        # Pre-seed test account if database is completely empty
        if not self.registered_accounts:
            self.registered_accounts["test@gmail.com"] = {
                "password": "test1234",
                "username": "testuser",
                "first_name": "Test",
                "middle_name": "Not Specified",
                "surname": "User",
                "age": "25",
                "dob": "2001-01-01",
                "height": "175",
                "weight": "70"
            }
            
        # Check if the entered value is a registered gmail address or username
        actual_email = None
        if email in self.registered_accounts:
            actual_email = email
        else:
            for acc_email, acc_details in self.registered_accounts.items():
                if acc_details.get("username") == email:
                    actual_email = acc_email
                    break
                    
        # If the account doesn't exist, notify them
        if not actual_email:
            self.google_info_label.text = "Account not found! Click 'Create Account' to register."
            self.google_info_label.theme_text_color = "Error"
            return
            
        # If password doesn't match
        account_data = self.registered_accounts[actual_email]
        stored_password = account_data["password"] if isinstance(account_data, dict) else account_data
        if stored_password != password:
            self.google_info_label.text = "Incorrect password! Please try again."
            self.google_info_label.theme_text_color = "Error"
            return
            
        # Sign in successful!
        print("\n" + "="*50, flush=True)
        print(f"         🔑 {provider.upper()} USER LOGIN SUCCESSFUL 🔑         ", flush=True)
        print("="*50, flush=True)
        print(f"Username/Email: {actual_email}", flush=True)
        print(f"Password      : {password}", flush=True)
        print("="*50 + "\n", flush=True)
        
        self.login_cred_dialog.dismiss()
        
        # Complete login flow
        self.login_method = provider
        self.login_value = actual_email
        self.complete_login_flow(provider, actual_email)

    def process_new_user_registration(self):
        # Read text fields
        first_name = self.root.ids.reg_first_name.text.strip()
        middle_name = self.root.ids.reg_middle_name.text.strip()
        surname = self.root.ids.reg_surname.text.strip()
        username = self.root.ids.reg_username.text.strip()
        gmail = self.root.ids.reg_gmail.text.strip()
        age = self.root.ids.reg_age.text.strip()
        dob = self.root.ids.reg_dob.text.strip()
        height = self.root.ids.reg_height.text.strip()
        weight = self.root.ids.reg_weight.text.strip()
        password = self.root.ids.reg_password.text.strip()
        confirm_pass = self.root.ids.reg_confirm_password.text.strip()
        
        # Validation
        if not first_name or not surname or not username or not gmail or not age or not dob or not password or not confirm_pass:
            self.show_dialog("Validation Error", "All fields are required except Middle Name, height, and weight.")
            return
            
        if password != confirm_pass:
            self.show_dialog("Validation Error", "Passwords do not match. Please verify your password entry.")
            return
            
        if not hasattr(self, 'registered_accounts'):
            self.registered_accounts = {}
            
        if gmail in self.registered_accounts:
            self.show_dialog("Registration Error", "An account with this gmail/email address already exists!")
            return
            
        # Register the user details
        self.registered_accounts[gmail] = {
            "password": password,
            "username": username,
            "first_name": first_name,
            "middle_name": middle_name if middle_name else "Not Specified",
            "surname": surname,
            "age": age,
            "dob": dob,
            "height": height if height else "Not Specified",
            "weight": weight if weight else "Not Specified"
        }
        self._save_user_data()
        
        # Log all credentials to the terminal in real time
        print("\n" + "="*60, flush=True)
        print("        🎉 NEW ACCOUNT REGISTERED SUCCESSFULLY 🎉        ", flush=True)
        print("="*60, flush=True)
        print(f"First Name   : {first_name}", flush=True)
        print(f"Middle Name  : {middle_name if middle_name else 'Not Specified'}", flush=True)
        print(f"Surname      : {surname}", flush=True)
        print(f"Username     : {username}", flush=True)
        print(f"Gmail Address: {gmail}", flush=True)
        print(f"Age          : {age}", flush=True)
        print(f"Date of Birth: {dob}", flush=True)
        print(f"Height (Opt) : {height if height else 'Not Specified'}", flush=True)
        print(f"Weight (Opt) : {weight if weight else 'Not Specified'}", flush=True)
        print(f"Password     : {password}", flush=True)
        print("="*60 + "\n", flush=True)
        
        # Clear fields
        self.root.ids.reg_first_name.text = ""
        self.root.ids.reg_middle_name.text = ""
        self.root.ids.reg_surname.text = ""
        self.root.ids.reg_username.text = ""
        self.root.ids.reg_gmail.text = ""
        self.root.ids.reg_age.text = ""
        self.root.ids.reg_dob.text = ""
        self.root.ids.reg_height.text = ""
        self.root.ids.reg_weight.text = ""
        self.root.ids.reg_password.text = ""
        self.root.ids.reg_confirm_password.text = ""
        
        # Complete login flow directly
        provider = getattr(self, "social_provider", "Google")
        self.login_method = provider
        self.login_value = gmail
        self.complete_login_flow(provider, gmail)

    def show_mobile_otp_dialog(self, phone):
        # Generate 6-digit OTP
        import random
        self.login_otp = str(random.randint(100000, 999999))
        self.login_method = "mobile"
        self.login_value = phone
        
        # Print OTP to terminal
        print("\n" + "="*50, flush=True)
        print("          MOBILE LOGIN ATTEMPT          ", flush=True)
        print("="*50, flush=True)
        print(f"Phone Number: {phone}", flush=True)
        print("-"*50, flush=True)
        print(f"Simulating SMS OTP dispatch to {phone}...", flush=True)
        print(f"--- [SMS OTP Verification Code]: {self.login_otp} ---", flush=True)
        print("="*50 + "\n", flush=True)
        
        self.show_login_otp_dialog(phone)

    def show_login_otp_dialog(self, value):
        from kivymd.uix.textfield import MDTextField
        self.otp_input = MDTextField(
            hint_text="6-Digit Verification Code",
            mode="rectangle",
            size_hint_y=None,
            height=dp(48)
        )
        
        layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            padding=[dp(10), dp(10), dp(10), dp(10)],
            size_hint_y=None,
            height=dp(70)
        )
        layout.add_widget(self.otp_input)
        
        self.otp_dialog = MDDialog(
            title="Enter OTP Code",
            text=f"A simulated verification code has been sent to {value}. Please check your terminal logs for the OTP.",
            type="custom",
            content_cls=layout,
            buttons=[
                MDRaisedButton(
                    text="Verify & Login",
                    md_bg_color=(0.85, 0.65, 0.13, 1),
                    text_color=(0.08, 0.08, 0.1, 1),
                    on_release=lambda x: self.verify_login_otp()
                ),
                MDRaisedButton(
                    text="Cancel",
                    on_release=lambda x: self.otp_dialog.dismiss()
                )
            ]
        )
        self.otp_dialog.open()

    def verify_login_otp(self):
        entered_otp = self.otp_input.text.strip()
        if entered_otp == self.login_otp:
            self.otp_dialog.dismiss()
            # Complete the login
            self.complete_login_flow(self.login_method, self.login_value)
        else:
            self.show_dialog("Invalid OTP", "The verification code you entered is incorrect. Please check the terminal logs for the code.")

    def complete_login_flow(self, method, value=None):
        loader = self.root.ids.login_loader
        loader_text = self.root.ids.loader_text
        
        if method == "mobile":
            loader_text.text = f"Verifying SMS code for {value}..."
        elif method in ["Google", "Facebook", "Apple", "Yahoo"]:
            loader_text.text = f"Verifying {method} OAuth for {value}..."
        elif method == "Guest":
            loader_text.text = "Entering as Guest..."
        else:
            loader_text.text = f"Signing in with {method}..."
            
        loader.opacity = 1
        loader.disabled = False
        
        # Simulate verification latency
        def complete_login(dt):
            loader.opacity = 0
            loader.disabled = True
            
            # Capture selected country and language preferences
            selected_dest = self.root.ids.login_destination_input.text
            selected_language = self.root.ids.login_language_input.text
            
            self.destination_country = selected_dest
            self.current_country = selected_dest
            self.preferred_language = selected_language
            self._save_user_data()
            
            # Synchronize Directory location chips and render medicines
            self.populate_location_chips()
            self.render_directory()
            
            self.root.transition.direction = "up"
            self.root.current = "main_screen"
            
        Clock.schedule_once(complete_login, 0.6)

    # ==================== GAME CONTROLLERS ====================
    def play_game(self):
        """Opens a game selection popup letting the user choose between Tic-Tac-Toe and Memory Match."""
        layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(12),
            padding=[dp(10), dp(10), dp(10), dp(10)],
            size_hint_y=None,
            height=dp(115)
        )
        
        btn_ttt = MDRaisedButton(
            text="Doctor's Tic-Tac-Toe (+50 P)",
            md_bg_color=(0.85, 0.65, 0.13, 1),
            text_color=(0.08, 0.08, 0.1, 1),
            bold=True,
            size_hint_x=1,
            on_release=lambda x: self.start_tic_tac_toe()
        )
        btn_mem = MDRaisedButton(
            text="Medical Memory Match (+50 P)",
            md_bg_color=(0.76, 0.12, 0.18, 1),
            text_color=(1, 1, 1, 1),
            bold=True,
            size_hint_x=1,
            on_release=lambda x: self.start_memory_match()
        )
        
        layout.add_widget(btn_ttt)
        layout.add_widget(btn_mem)
        
        self.game_selection_dialog = MDDialog(
            title="Choose a Mini-Game",
            type="custom",
            content_cls=layout,
            buttons=[
                MDRaisedButton(
                    text="Close",
                    on_release=lambda x: self.game_selection_dialog.dismiss()
                )
            ]
        )
        self.game_selection_dialog.open()

    def start_tic_tac_toe(self):
        """Launches a Tic-Tac-Toe game popup where the user plays against the AI Doctor."""
        if hasattr(self, 'game_selection_dialog') and self.game_selection_dialog:
            self.game_selection_dialog.dismiss()
            
        from kivy.uix.gridlayout import GridLayout
        from kivy.uix.button import Button
        
        self.game_board = [""] * 9
        self.game_buttons = []
        self.game_dialog = None
        
        grid = GridLayout(cols=3, spacing=dp(6), size_hint_y=None, height=dp(186))
        
        for i in range(9):
            btn = Button(
                text="",
                font_size="26sp",
                bold=True,
                background_normal="",
                background_color=(0.18, 0.18, 0.22, 1),
                color=(0.95, 0.95, 0.98, 1),
                on_release=lambda x, idx=i: self.make_game_move(idx)
            )
            self.game_buttons.append(btn)
            grid.add_widget(btn)
            
        self.game_status_label = MDLabel(
            text="Your turn (X). Play against the AI Doctor!",
            halign="center",
            theme_text_color="Secondary",
            size_hint_y=None,
            height=dp(30)
        )
        
        layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            padding=[dp(10), dp(10), dp(10), dp(10)],
            size_hint_y=None,
            height=dp(236)
        )
        layout.add_widget(self.game_status_label)
        layout.add_widget(grid)
        
        self.game_dialog = MDDialog(
            title="Doctor's Tic-Tac-Toe",
            type="custom",
            content_cls=layout,
            buttons=[
                MDRaisedButton(
                    text="Reset Game",
                    md_bg_color=(0.76, 0.12, 0.18, 1),
                    text_color=(1, 1, 1, 1),
                    on_release=lambda x: self.reset_game()
                ),
                MDRaisedButton(
                    text="Close",
                    md_bg_color=(0.85, 0.65, 0.13, 1),
                    text_color=(0.08, 0.08, 0.1, 1),
                    on_release=lambda x: self.game_dialog.dismiss()
                )
            ]
        )
        self.game_dialog.open()

    def start_memory_match(self):
        """Launches a vector-icon Medical Memory Match game popup (no tofu emojis!)."""
        if hasattr(self, 'game_selection_dialog') and self.game_selection_dialog:
            self.game_selection_dialog.dismiss()
            
        from kivy.uix.gridlayout import GridLayout
        import random
        
        # 8 pairs of KivyMD Material vector icon names = 16 cards
        icon_pairs = [
            "stethoscope", "pill", "bandage", "needle",
            "hospital-box", "dna", "flask", "thermometer"
        ] * 2
        random.shuffle(icon_pairs)
        
        self.memory_board = icon_pairs
        self.memory_revealed = [False] * 16
        self.memory_selected = []
        self.memory_cards = []
        self.memory_icons = []
        self.memory_dialog = None
        self.memory_busy = False
        
        grid = GridLayout(cols=4, spacing=dp(6), size_hint_y=None, height=dp(244))
        
        for i in range(16):
            card = MDCard(
                radius=[dp(10)] * 4,
                md_bg_color=(0.18, 0.18, 0.22, 1),
                line_color=(0.3, 0.3, 0.36, 1),
                line_width=1,
                elevation=0,
                ripple_behavior=True,
                on_release=lambda x, idx=i: self.make_memory_move(idx)
            )
            ico = MDIcon(
                icon="help",
                theme_text_color="Custom",
                text_color=(0.65, 0.68, 0.75, 1),
                font_size="24sp",
                halign="center",
                pos_hint={"center_x": 0.5, "center_y": 0.5}
            )
            card.add_widget(ico)
            self.memory_cards.append(card)
            self.memory_icons.append(ico)
            grid.add_widget(card)
            
        self.memory_status_label = MDLabel(
            text="Tap cards to find the matching medical pairs!",
            halign="center",
            theme_text_color="Secondary",
            size_hint_y=None,
            height=dp(30)
        )
        
        layout = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            padding=[dp(8), dp(10), dp(8), dp(10)],
            size_hint_y=None,
            height=dp(294)
        )
        layout.add_widget(self.memory_status_label)
        layout.add_widget(grid)
        
        self.memory_dialog = MDDialog(
            title="Medical Memory Match",
            type="custom",
            content_cls=layout,
            buttons=[
                MDRaisedButton(
                    text="Reset Game",
                    md_bg_color=(0.76, 0.12, 0.18, 1),
                    text_color=(1, 1, 1, 1),
                    on_release=lambda x: self.reset_memory_game()
                ),
                MDRaisedButton(
                    text="Close",
                    md_bg_color=(0.85, 0.65, 0.13, 1),
                    text_color=(0.08, 0.08, 0.1, 1),
                    on_release=lambda x: self.memory_dialog.dismiss()
                )
            ]
        )
        self.memory_dialog.open()

    def make_memory_move(self, idx):
        if self.memory_busy or self.memory_revealed[idx] or idx in self.memory_selected:
            return
            
        # Reveal vector icon card in Black Clover Gold highlight
        self.memory_icons[idx].icon = self.memory_board[idx]
        self.memory_icons[idx].text_color = (0.85, 0.65, 0.13, 1)
        self.memory_cards[idx].md_bg_color = (0.24, 0.2, 0.12, 1)
        self.memory_cards[idx].line_color = (0.85, 0.65, 0.13, 0.8)
        self.memory_selected.append(idx)
        
        if len(self.memory_selected) == 2:
            self.memory_busy = True
            idx1, idx2 = self.memory_selected
            if self.memory_board[idx1] == self.memory_board[idx2]:
                self.memory_revealed[idx1] = True
                self.memory_revealed[idx2] = True
                
                # Matched green-emerald glow
                for m_i in (idx1, idx2):
                    self.memory_cards[m_i].md_bg_color = (0.12, 0.24, 0.16, 1)
                    self.memory_cards[m_i].line_color = (0.25, 0.78, 0.42, 0.9)
                    self.memory_icons[m_i].text_color = (0.35, 0.9, 0.52, 1)
                
                self.memory_selected = []
                self.memory_busy = False
                
                if all(self.memory_revealed):
                    self.memory_status_label.text = "You matched all cards! +50 Health Points!"
                    self.user_points += 50
                    self.add_notification("Mini-Game Victory", "You completed Medical Memory Match and earned +50 Points!")
                    self._save_user_data()
                else:
                    self.memory_status_label.text = "Nice! You found a matching pair!"
            else:
                self.memory_status_label.text = "Not a match! Try again..."
                Clock.schedule_once(lambda dt: self.flip_back_cards(idx1, idx2), 0.75)

    def flip_back_cards(self, idx1, idx2):
        for f_i in (idx1, idx2):
            self.memory_icons[f_i].icon = "help"
            self.memory_icons[f_i].text_color = (0.65, 0.68, 0.75, 1)
            self.memory_cards[f_i].md_bg_color = (0.18, 0.18, 0.22, 1)
            self.memory_cards[f_i].line_color = (0.3, 0.3, 0.36, 1)
        
        self.memory_selected = []
        self.memory_busy = False
        self.memory_status_label.text = "Tap cards to find matching pairs."

    def reset_memory_game(self):
        import random
        icon_pairs = [
            "stethoscope", "pill", "bandage", "needle",
            "hospital-box", "dna", "flask", "thermometer"
        ] * 2
        random.shuffle(icon_pairs)
        self.memory_board = icon_pairs
        self.memory_revealed = [False] * 16
        self.memory_selected = []
        self.memory_busy = False
        
        for card, ico in zip(self.memory_cards, self.memory_icons):
            ico.icon = "help"
            ico.text_color = (0.65, 0.68, 0.75, 1)
            card.md_bg_color = (0.18, 0.18, 0.22, 1)
            card.line_color = (0.3, 0.3, 0.36, 1)
            
        self.memory_status_label.text = "Tap cards to find the matching medical pairs!"

    def make_game_move(self, idx):
        if self.game_board[idx] != "" or self.check_game_winner():
            return
            
        # User move (Black Clover Gold)
        self.game_board[idx] = "X"
        self.game_buttons[idx].text = "X"
        self.game_buttons[idx].color = (0.85, 0.65, 0.13, 1)
        self.game_buttons[idx].background_color = (0.24, 0.2, 0.12, 1)
        
        winner = self.check_game_winner()
        if winner == "X":
            self.game_status_label.text = "You won! +50 Health Points added!"
            self.user_points += 50
            self.add_notification("Mini-Game Victory", "You beat the AI Doctor in Tic-Tac-Toe (+50 Points)!")
            self._save_user_data()
            return
        elif "" not in self.game_board:
            self.game_status_label.text = "It's a draw! Try again!"
            return
            
        self.game_status_label.text = "Doctor is thinking..."
        Clock.schedule_once(lambda dt: self.make_ai_move(), 0.45)

    def make_ai_move(self):
        if "" not in self.game_board or self.check_game_winner():
            return
            
        import random
        empty_indices = [i for i, val in enumerate(self.game_board) if val == ""]
        if empty_indices:
            ai_idx = random.choice(empty_indices)
            self.game_board[ai_idx] = "O"
            self.game_buttons[ai_idx].text = "O"
            self.game_buttons[ai_idx].color = (0.95, 0.32, 0.38, 1) # Crimson accent
            self.game_buttons[ai_idx].background_color = (0.24, 0.12, 0.14, 1)
            
            winner = self.check_game_winner()
            if winner == "O":
                self.game_status_label.text = "Doctor won! Tap Reset to play again."
            elif "" not in self.game_board:
                self.game_status_label.text = "It's a draw! Try again!"
            else:
                self.game_status_label.text = "Your turn (X)."

    def check_game_winner(self):
        win_coords = [
            (0, 1, 2), (3, 4, 5), (6, 7, 8),
            (0, 3, 6), (1, 4, 7), (2, 5, 8),
            (0, 4, 8), (2, 4, 6)
        ]
        for c1, c2, c3 in win_coords:
            if self.game_board[c1] != "" and self.game_board[c1] == self.game_board[c2] == self.game_board[c3]:
                return self.game_board[c1]
        return None

    def reset_game(self):
        self.game_board = [""] * 9
        for btn in self.game_buttons:
            btn.text = ""
            btn.background_color = (0.18, 0.18, 0.22, 1)
        self.game_status_label.text = "Your turn (X). Play against the AI Doctor!"

    def handle_logout(self):
        """Logs the user out and slides down back to the login screen."""
        self.root.transition.direction = "down"
        self.root.current = "login_screen"
        self.root.ids.phone_input.text = ""

    # ==================== LOGIN PREFERENCES DROPDOWNS ====================
    def open_detail_comparison_menu(self, button, med):
        """Opens dropdown menu to select home country for comparison inside details view."""
        import med_database
        countries = med_database.get_countries()
        menu_items = [{
            "viewclass": "OneLineListItem",
            "text": c,
            "on_release": lambda x=c: self.set_detail_comparison_country(x, button, med)
        } for c in countries]
        
        self.detail_comp_menu = MDDropdownMenu(
            caller=button,
            items=menu_items,
            width_mult=4
        )
        self.detail_comp_menu.open()

    def set_detail_comparison_country(self, country_name, button, med):
        self.home_country = country_name
        self._save_user_data()
        if hasattr(button, 'text'):
            button.text = f"{country_name}  >"
        self.detail_comp_menu.dismiss()
        self._show_details_dialog(med)

    def open_login_destination_menu(self, text_field):
        """Opens dropdown menu to select destination travel country during login."""
        text_field.focus = False
        countries = ["Global (All)"] + med.get_countries()
        menu_items = [{
            "viewclass": "OneLineListItem",
            "text": c,
            "on_release": lambda x=c: self.set_login_destination_country(x, text_field)
        } for c in countries]
        
        self.login_dest_menu = MDDropdownMenu(
            caller=text_field,
            items=menu_items,
            width_mult=4
        )
        self.login_dest_menu.open()

    def set_login_destination_country(self, country_name, text_field):
        text_field.text = country_name
        self.login_dest_menu.dismiss()

    def open_login_language_menu(self, text_field):
        """Opens dropdown menu to select preferred language during login."""
        text_field.focus = False
        languages = ["English", "Japanese", "Spanish", "French", "German", "Korean", "Hindi", "Nepali", "Chinese"]
        menu_items = [{
            "viewclass": "OneLineListItem",
            "text": l,
            "on_release": lambda x=l: self.set_login_language(x, text_field)
        } for l in languages]
        
        self.login_language_menu = MDDropdownMenu(
            caller=text_field,
            items=menu_items,
            width_mult=4
        )
        self.login_language_menu.open()

    def set_login_language(self, language_name, text_field):
        text_field.text = language_name
        self.login_language_menu.dismiss()

    # ==================== CHIPS GENERATORS & LISTENERS ====================
    def populate_location_chips(self):
        if not hasattr(self.root, 'ids') or 'country_chips_container' not in self.root.ids:
            return
        container = self.root.ids.country_chips_container
        container.clear_widgets()
        
        locations = [
            ("Global (All)", "Global"),
            ("Japan", "Japan"),
            ("France", "France"),
            ("Spain", "Spain"),
            ("Germany", "Germany"),
            ("South Korea", "S. Korea"),
            ("USA", "USA"),
            ("UK", "UK"),
            ("India", "India")
        ]
        
        # If user logged in targeting a specific destination country, only show that country chip
        dest = getattr(self, "destination_country", "Global (All)")
        if dest != "Global (All)":
            locations = [loc for loc in locations if loc[0] == dest]
            
        for name, label in locations:
            is_active = (name == self.current_country)
            chip = CountryChip(
                text=label,
                active=is_active,
                on_select=lambda val, n=name: self.select_location_chip(n)
            )
            container.add_widget(chip)
            
    def select_location_chip(self, country_name):
        self.current_country = country_name
        self.populate_location_chips()
        self.populate_category_chips()
        self.render_directory()
        self.execute_search()

    def populate_category_chips(self):
        if not hasattr(self.root, 'ids') or 'category_chips_container' not in self.root.ids:
            return
        container = self.root.ids.category_chips_container
        container.clear_widgets()
        
        categories = [
            ("All", "border-all"),
            ("Pain Reliever", "pill"),
            ("Cold & Flu", "thermometer"),
            ("Digestive Health", "bottle-tonic-plus"),
            ("Allergy", "flower"),
            ("First Aid", "bandage"),
            ("Supplements", "leaf")
        ]
        
        for name, icon in categories:
            is_active = (name == self.current_category)
            chip = CategoryChip(
                text=name,
                icon_name=icon,
                active=is_active,
                on_select=lambda val, n=name: self.select_category_chip(n)
            )
            container.add_widget(chip)
            
    def select_category_chip(self, category_name):
        self.current_category = category_name
        self.populate_category_chips()
        self.render_directory()
        self.execute_search()

    def populate_popular_searches(self):
        if not hasattr(self.root, 'ids') or 'popular_search_chips' not in self.root.ids:
            return
        container = self.root.ids.popular_search_chips
        container.clear_widgets()
        
        tags = ["Loxonin S", "Tylenol", "Headache", "Fever", "Indigestion", "Allergy"]
        for tag in tags:
            chip = CountryChip(
                text=tag,
                active=False,
                on_select=lambda val: self.trigger_popular_search(val)
            )
            chip.size = (dp(96), dp(34))
            container.add_widget(chip)
            
    def trigger_popular_search(self, term):
        self.root.ids.search_field.text = term.strip()
        self.execute_search()

    # ==================== NETWORK STATUS CONTROLLERS ====================
    def check_connection(self):
        """Asynchronously tests connection to update UI states in a background thread."""
        def run_check():
            try:
                # Run the blocking network call in a background thread
                res = requests.get("https://api.fda.gov", timeout=1.5)
                online = True
            except Exception:
                online = False
            # Safely set is_online on the main thread
            Clock.schedule_once(lambda dt: setattr(self, 'is_online', online), 0)
        threading.Thread(target=run_check, daemon=True).start()

    def animate_status_led(self, dt):
        if not hasattr(self.root, 'ids') or 'status_led' not in self.root.ids:
            return
        led = self.root.ids.status_led
        if self.is_online:
            # Pulsing Green (toggle opacity between 1.0 and 0.2)
            self.led_state = not getattr(self, 'led_state', True)
            led.md_bg_color = [0.08, 0.94, 0.4, 1.0 if self.led_state else 0.2]
        else:
            # Solid Red
            led.md_bg_color = [0.9, 0.1, 0.1, 1.0]

    # ==================== DIRECTORY VIEW CONTROLLERS ====================
    def render_directory(self):
        """Displays filtered cards list in the directory grid."""
        grid = self.root.ids.directory_grid
        grid.clear_widgets()
        
        country = None if self.current_country == "Global (All)" else self.current_country
        category = None if self.current_category == "All" else self.current_category
        
        meds = med.get_medicines_by_filters(country=country, category=category)
        
        if not meds:
            grid.add_widget(MDLabel(
                text="No curated medicines found in this category/location.",
                halign="center",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=100
            ))
            return
            
        # Cap Home feed to 15 cards for silky 60fps scrolling, with quick jump to full catalog
        display_limit = 15
        for item in meds[:display_limit]:
            grid.add_widget(MobileMedicineCard(item))

        if len(meds) > display_limit:
            is_dark = (self.theme_cls.theme_style == "Dark")
            more_card = NonBlockingCard(
                size_hint_y=None,
                height=dp(48),
                radius=[dp(14)] * 4,
                md_bg_color=(0.16, 0.14, 0.11, 1) if is_dark else (1, 1, 1, 1),
                line_color=(0.85, 0.65, 0.13, 0.55) if is_dark else (1.0, 0.42, 0.36, 0.5),
                line_width=1,
                elevation=0,
                ripple_behavior=True,
                on_release=lambda x: self.switch_tab("search")
            )
            more_card.add_widget(MDLabel(
                text=f"Browse All {len(meds)} Medicines in Search  >",
                halign="center",
                valign="middle",
                bold=True,
                font_style="Subtitle2",
                theme_text_color="Custom",
                text_color=(0.85, 0.65, 0.13, 1) if is_dark else (1.0, 0.42, 0.36, 1)
            ))
            grid.add_widget(more_card)

    def open_country_menu(self, button):
        """Builds and opens the dropdown selector for countries."""
        countries = ["Global (All)"] + med.get_countries()
        menu_items = [{
            "viewclass": "OneLineListItem",
            "text": c,
            "on_release": lambda x=c: self.set_country(x)
        } for c in countries]
        
        self.country_menu = MDDropdownMenu(
            caller=button,
            items=menu_items,
            width_mult=4
        )
        self.country_menu.open()

    def set_country(self, country_name):
        self.current_country = country_name
        self.root.ids.country_btn.text = f"Location: {country_name}"
        self.country_menu.dismiss()
        self.render_directory()

    def open_category_menu(self, button):
        """Builds and opens the dropdown selector for categories."""
        country = None if self.current_country == "Global (All)" else self.current_country
        categories = ["All"] + med.get_categories(country=country)
        menu_items = [{
            "viewclass": "OneLineListItem",
            "text": cat,
            "on_release": lambda x=cat: self.set_category(x)
        } for cat in categories]
        
        self.category_menu = MDDropdownMenu(
            caller=button,
            items=menu_items,
            width_mult=4
        )
        self.category_menu.open()

    def set_category(self, cat_name):
        self.current_category = cat_name
        self.root.ids.category_btn.text = f"Category: {cat_name}"
        self.category_menu.dismiss()
        self.render_directory()

    # ==================== SEARCH TAB CONTROLLERS ====================
    def toggle_search_source(self):
        if self.search_source == "Local Database":
            self.search_source = "OpenFDA Directory"
        elif self.search_source == "OpenFDA Directory":
            self.search_source = "Global Online Search"
        else:
            self.search_source = "Local Database"
        self.root.ids.search_source_btn.text = self.search_source

    def execute_search(self):
        if not hasattr(self.root, "ids") or "search_grid" not in self.root.ids:
            return
        query = self.root.ids.search_field.text.strip()
        grid = self.root.ids.search_grid
        grid.clear_widgets()

        country = None if self.current_country == "Global (All)" else self.current_country
        category = None if self.current_category == "All" else self.current_category
            
        if self.search_source == "Local Database":
            if query:
                results = med.search_local_medicines(query)
                if country:
                    results = [m for m in results if m.get("country") == country]
                if category:
                    results = [m for m in results if m.get("category") == category]
            else:
                results = med.get_medicines_by_filters(country=country, category=category)

            if not results:
                grid.add_widget(MDLabel(
                    text="No matching medicines in Local Database.\nTry adjusting filters or switching Source to OpenFDA / Global Online.",
                    halign="center",
                    theme_text_color="Secondary",
                    size_hint_y=None,
                    height=dp(90)
                ))
                return
            limit = len(results) if query else 20
            for m in results[:limit]:
                grid.add_widget(MobileMedicineCard(m))
            if not query and len(results) > limit:
                is_dark = (self.theme_cls.theme_style == "Dark")
                show_all_btn = MDRaisedButton(
                    text=f"Show All {len(results)} Medicines",
                    md_bg_color=(0.18, 0.18, 0.22, 1) if is_dark else (0.9, 0.92, 0.94, 1),
                    text_color=(0.85, 0.65, 0.13, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                    size_hint_x=1,
                    on_release=lambda x, rem=results[limit:]: self._append_remaining_search_results(x, rem)
                )
                grid.add_widget(show_all_btn)
        elif self.search_source == "OpenFDA Directory":
            if not query:
                grid.add_widget(MDLabel(
                    text="Enter a drug name or active ingredient to query live OpenFDA.",
                    halign="center",
                    theme_text_color="Secondary",
                    size_hint_y=None,
                    height=dp(80)
                ))
                return
            if not self.is_online:
                dialog = MDDialog(
                    title="Offline",
                    text="Internet connectivity is required to query live OpenFDA. Switch to Local Database source.",
                    buttons=[MDRaisedButton(text="OK", on_release=lambda x: dialog.dismiss())]
                )
                dialog.open()
                return
            grid.add_widget(MDLabel(
                text=f"Searching OpenFDA for '{query}'...",
                halign="center",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=dp(80)
            ))
            threading.Thread(target=self._run_fda_search_thread, args=(query,), daemon=True).start()
        elif self.search_source == "Global Online Search":
            if not query:
                grid.add_widget(MDLabel(
                    text="Enter a product or ingredient name to search global online databases.",
                    halign="center",
                    theme_text_color="Secondary",
                    size_hint_y=None,
                    height=dp(80)
                ))
                return
            if not self.is_online:
                dialog = MDDialog(
                    title="Offline",
                    text="Internet connectivity is required for Global Online Search. Switch to Local Database source.",
                    buttons=[MDRaisedButton(text="OK", on_release=lambda x: dialog.dismiss())]
                )
                dialog.open()
                return
            grid.add_widget(MDLabel(
                text=f"Searching global online registries for '{query}'...",
                halign="center",
                theme_text_color="Secondary",
                size_hint_y=None,
                height=dp(80)
            ))
            threading.Thread(target=self._run_global_search_thread, args=(query,), daemon=True).start()

    def _append_remaining_search_results(self, btn, remaining):
        grid = self.root.ids.search_grid
        if btn in grid.children:
            grid.remove_widget(btn)
        for m in remaining:
            grid.add_widget(MobileMedicineCard(m))

    def _run_fda_search_thread(self, query):
        fda_res = openfda_helper.search_openfda_by_name(query, limit=5)
        Clock.schedule_once(lambda dt: self._update_fda_search_ui(fda_res), 0)

    def _update_fda_search_ui(self, fda_res):
        grid = self.root.ids.search_grid
        grid.clear_widgets()
        if not fda_res:
            grid.add_widget(MDLabel(text="No results found in OpenFDA.", halign="center"))
            return
            
        for m in fda_res:
            m_card = {
                "name": m["brand_name"],
                "generic_name": m["generic_name"],
                "category": m["product_type"],
                "uses": [m["uses"]],
                "dosage": m["dosage"],
                "warnings": [m["warnings"]],
                "precautions": m["precautions"],
                "price": "FDA OTC Product",
                "shop_link": f"https://www.google.com/search?q={m['brand_name']}",
                "resolved_via": "OpenFDA API",
                "country": "USA",
                "image_url": m.get("image_url", "")
            }
            grid.add_widget(MobileMedicineCard(m_card))

    def _run_global_search_thread(self, query):
        import online_resolver
        res = online_resolver.search_medicine_globally_online(query)
        Clock.schedule_once(lambda dt: self._update_global_search_ui(res), 0)

    def _update_global_search_ui(self, res):
        grid = self.root.ids.search_grid
        grid.clear_widgets()
        if not res:
            grid.add_widget(MDLabel(text="No results found in global online databases.", halign="center"))
            return
        grid.add_widget(MobileMedicineCard(res))

    # ==================== BARCODE SCANNER CONTROLLERS ====================
    def init_camera_widget(self):
        """Dynamically instantiates Kivy Camera only on demand to prevent Android permission startup crashes."""
        if hasattr(self.root, "ids") and "scanner_camera" in self.root.ids:
            return self.root.ids.scanner_camera
            
        from kivy.uix.camera import Camera
        cam = Camera(
            resolution=(640, 480),
            play=False,
            keep_ratio=True,
            allow_stretch=True
        )
        self.root.ids.camera_container.add_widget(cam)
        self.root.ids["scanner_camera"] = cam
        return cam

    def _activate_camera_stream(self):
        """Activates the Kivy camera widget and live background barcode scanner."""
        try:
            cam = self.init_camera_widget()
            cam.play = True
        except Exception as e:
            print(f"[Scanner] Failed to initialize camera: {e}")
            self.show_dialog(
                "Camera Unavailable", 
                "Could not open the device camera. You can still type any UPC/EAN barcode manually below or tap 'Try Demo Scan'."
            )
            return
            
        self.scan_paused = False
        self.is_scanning_frame = False
        
        # Start automatic background frame scanning loop (ticks every 0.5s in fast mode)
        if not self.auto_scan_event:
            self.auto_scan_event = Clock.schedule_interval(self.auto_scan_tick, 0.5)
            print("[Scanner] Automatic live barcode scanning loop started.")

    def start_camera(self):
        """Requests Android CAMERA permission asynchronously before starting live camera feed."""
        from kivy.utils import platform
        if platform == 'android':
            try:
                from android.permissions import request_permissions, check_permission, Permission
                if not check_permission(Permission.CAMERA):
                    def on_perm_result(permissions, grants):
                        if grants and all(grants):
                            Clock.schedule_once(lambda dt: self._activate_camera_stream(), 0)
                        else:
                            Clock.schedule_once(lambda dt: self.show_dialog(
                                "Camera Permission Required",
                                "Camera access is needed to scan barcodes live. You can still type a barcode manually below."
                            ), 0)
                    request_permissions([Permission.CAMERA], on_perm_result)
                    return
            except Exception as e:
                print(f"[Scanner] Android permission check warning: {e}")

        self._activate_camera_stream()

    def stop_camera(self):
        """Stops the camera feed and automatic scanning loop."""
        if hasattr(self.root, "ids") and "scanner_camera" in self.root.ids:
            self.root.ids.scanner_camera.play = False
        if self.auto_scan_event:
            self.auto_scan_event.cancel()
            self.auto_scan_event = None
            print("[Scanner] Automatic live barcode scanning loop stopped.")

    def auto_scan_tick(self, dt):
        """Tick event that captures the current texture frame and decodes it in fast mode."""
        if not hasattr(self.root, "ids") or "scanner_camera" not in self.root.ids:
            return
            
        if self.scan_paused or not self.root.ids.scanner_camera.play:
            return
            
        if self.is_scanning_frame:
            return
            
        cam = self.root.ids.scanner_camera
        if not cam.texture:
            return
            
        try:
            size = cam.texture.size
            pixels = cam.texture.pixels
            colorfmt = cam.texture.colorfmt.upper()
            if colorfmt in ['RGBA', 'BGRA']:
                pil_img = PILImage.frombytes('RGBA', size, pixels)
            else:
                pil_img = PILImage.frombytes('RGB', size, pixels)
                
            self.is_scanning_frame = True
            threading.Thread(target=self._auto_scan_frame_thread, args=(pil_img,), daemon=True).start()
        except Exception:
            pass

    def _auto_scan_frame_thread(self, pil_img):
        try:
            code, code_type = barcode_helper.decode_barcode(pil_img, fast_mode=True)
            if code:
                print(f"[AutoScan] Detected barcode: {code} ({code_type})")
                Clock.schedule_once(lambda dt: self.handle_auto_scan_success(code), 0)
            else:
                self.is_scanning_frame = False
        except Exception:
            self.is_scanning_frame = False

    def handle_auto_scan_success(self, code):
        self.scan_paused = True
        self.is_scanning_frame = False
        self.resolve_barcode(code)

    def capture_and_scan(self):
        """Manual capture fallback trigger using full multi-angle exhaustive OpenCV decoding."""
        if not hasattr(self.root, "ids") or "scanner_camera" not in self.root.ids:
            self.show_dialog(
                "Camera Not Active",
                "The camera stream is not active. Enter a barcode manually below or tap 'Try Demo Scan'."
            )
            return
        cam = self.root.ids.scanner_camera
        if not cam.play:
            self.start_camera()
            return
            
        self.scan_paused = True
        pil_img = None
        if cam.texture:
            try:
                size = cam.texture.size
                pixels = cam.texture.pixels
                colorfmt = cam.texture.colorfmt.upper()
                if colorfmt in ['RGBA', 'BGRA']:
                    pil_img = PILImage.frombytes('RGBA', size, pixels)
                else:
                    pil_img = PILImage.frombytes('RGB', size, pixels)
            except Exception:
                pass
                
        if pil_img:
            threading.Thread(target=self._scan_frame_thread, args=(pil_img,), daemon=True).start()
        else:
            self.show_dialog(
                "Scan Failed", 
                "Could not capture frame from the camera stream.",
                on_dismiss=lambda: setattr(self, "scan_paused", False)
            )

    def _scan_frame_thread(self, pil_img):
        code, code_type = barcode_helper.decode_barcode(pil_img, fast_mode=False)
        if code:
            Clock.schedule_once(lambda dt: self.resolve_barcode(code), 0)
        else:
            def resume():
                self.scan_paused = False
                self.is_scanning_frame = False
            Clock.schedule_once(lambda dt: self.show_dialog(
                "Scan Failed", 
                "No barcode detected in the frame. Make sure the lighting is bright, the code is close to the lens, and the image is in focus.",
                on_dismiss=resume
            ), 0)

    def trigger_demo_barcode(self):
        """Populates a real Japanese OTC medicine barcode (Pabron Gold A) for quick testing."""
        demo_code = "4987306054233"
        if hasattr(self.root, "ids") and "manual_barcode_field" in self.root.ids:
            self.root.ids.manual_barcode_field.text = demo_code
        self.scan_paused = True
        self.resolve_barcode(demo_code)

    def execute_manual_scan(self):
        barcode = self.root.ids.manual_barcode_field.text.strip()
        if barcode:
            self.scan_paused = True
            self.resolve_barcode(barcode)

    def resolve_barcode(self, barcode):
        """Searches registries for the barcode in a background thread."""
        threading.Thread(target=self._resolve_barcode_thread, args=(barcode,), daemon=True).start()

    def _resolve_barcode_thread(self, barcode):
        resolved = barcode_helper.lookup_barcode_in_databases(barcode)
        Clock.schedule_once(lambda dt: self._show_barcode_result_ui(resolved, barcode), 0)

    def _show_barcode_result_ui(self, resolved, barcode):
        if resolved:
            card_data = {
                "name": resolved.get("brand_name", resolved.get("name", "Unknown Brand")),
                "generic_name": resolved.get("generic_name", "Unknown Active Ingredient"),
                "category": resolved.get("category", resolved.get("product_type", "OTC Medicine")),
                "country": resolved.get("country", "Global Database"),
                "uses": resolved.get("uses", "No usage details found."),
                "benefits": resolved.get("benefits", []),
                "dosage": resolved.get("dosage", "Refer to package instructions."),
                "warnings": resolved.get("warnings", []),
                "precautions": resolved.get("precautions", ""),
                "price": resolved.get("price", ""),
                "shop_link": resolved.get("shop_link", ""),
                "resolved_via": resolved.get("resolved_via", "Barcode Scan"),
                "image_url": resolved.get("image_url", "")
            }
            self._record_history(card_data, source=f"Barcode ({barcode})")
            self.show_medication_details(card_data, from_scan=True)
        else:
            def resume():
                self.scan_paused = False
                self.is_scanning_frame = False
            self.show_dialog(
                "Not Found", 
                f"Barcode '{barcode}' could not be resolved in the registries.",
                on_dismiss=resume
            )

    # ==================== AI CHAT CONTROLLERS ====================
    def toggle_chat_persona(self):
        if "Health" in self.chat_persona:
            self.chat_persona = "Codebase Dev Assistant"
        else:
            self.chat_persona = "AI Health Consultant"
        self.root.ids.chat_persona_btn.text = self.chat_persona
        self.render_chat_feed()

    def clear_chat(self):
        if "Health" in self.chat_persona:
            self.health_chat_history = [{
                "role": "assistant",
                "content": "Hello! I am your AI Health Consultant. Describe symptoms, ask about health problems, or ask for regional OTC medicine recommendations."
            }]
        else:
            self.dev_chat_history = [{
                "role": "assistant",
                "content": "Hello! I am the lead Developer of PharmaGlobe Mobile. I can explain the KivyMD frontend, Buildozer packaging specs, OpenCV scanners, or help you write code."
            }]
        self.render_chat_feed()

    def render_chat_feed(self):
        """Redraws the chat feed based on active persona's history."""
        feed = self.root.ids.chat_grid
        feed.clear_widgets()
        
        history = self.health_chat_history if "Health" in self.chat_persona else self.dev_chat_history
        
        for msg in history:
            feed.add_widget(ChatBubble(msg["role"], msg["content"]))
            
        # Scroll to bottom after drawing
        Clock.schedule_once(lambda dt: self.scroll_chat_to_bottom(), 0.1)

    def scroll_chat_to_bottom(self):
        self.root.ids.chat_scroll.scroll_y = 0

    def ask_ai_about_med(self, med_item):
        """Navigates to AI Health Consultant and asks about the currently viewed medicine."""
        med_name = med_item.get("name", "this medicine")
        country = med_item.get("country", "")
        self.chat_persona = "AI Health Consultant"
        if hasattr(self.root, "ids") and "chat_persona_btn" in self.root.ids:
            self.root.ids.chat_persona_btn.text = self.chat_persona
        self.go_back_to_main()
        self.switch_tab("chat")
        prompt = f"Tell me the key uses, safe dosage, age limits, and precautions for {med_name}" + (f" ({country})" if country else "") + "."
        self.root.ids.chat_input_field.text = prompt
        self.send_chat_message()

    def send_chat_message(self):
        user_text = self.root.ids.chat_input_field.text.strip()
        if not user_text:
            return
            
        # Clear field
        self.root.ids.chat_input_field.text = ""
        
        # Add to local history
        target_history = self.health_chat_history if "Health" in self.chat_persona else self.dev_chat_history
        target_history.append({"role": "user", "content": user_text})
        
        self.render_chat_feed()
        
        # Trigger response generation
        Clock.schedule_once(lambda dt: self._generate_ai_response(user_text), 0.1)

    def _generate_ai_response(self, user_msg):
        target_history = self.health_chat_history if "Health" in self.chat_persona else self.dev_chat_history
        
        # Add a visual "Thinking" bubble
        chat_grid = self.root.ids.chat_grid
        thinking_bubble = ChatBubble("assistant", "AI is thinking...")
        chat_grid.add_widget(thinking_bubble)
        Clock.schedule_once(lambda dt: self.scroll_chat_to_bottom(), 0.1)
        
        def run_ai():
            try:
                response = ai_helper.generate_chat_response(
                    persona=self.chat_persona,
                    chat_history=target_history[:-1],  # Exclude current prompt
                    user_message=user_msg,
                    api_key=self.gemini_key,
                    preferred_language=getattr(self, "preferred_language", "English"),
                    current_country=self.current_country,
                    home_country=getattr(self, "home_country", "USA")
                )
            except Exception as e:
                response = f"Error generating response: {e}"
                
            def update_ui(dt):
                if thinking_bubble in chat_grid.children:
                    chat_grid.remove_widget(thinking_bubble)
                target_history.append({"role": "assistant", "content": response})
                self.render_chat_feed()
            Clock.schedule_once(update_ui, 0)
            
        threading.Thread(target=run_ai, daemon=True).start()

    # ==================== SETTINGS DIALOGS ====================
    def show_key_dialog(self):
        """Displays dialog box to enter Gemini API key securely."""
        from kivymd.uix.textfield import MDTextField
        is_dark = (self.theme_cls.theme_style == "Dark")
        
        box = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=dp(90))
        key_input = MDTextField(
            hint_text="Paste Gemini API Key (optional)",
            password=True,
            text=self.gemini_key,
            line_color_focus=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0)
        )
        box.add_widget(key_input)
        
        def save_key(x):
            self.gemini_key = key_input.text.strip()
            self._save_user_data()
            self.key_dialog.dismiss()
            msg = "Gemini API Key saved and active!" if self.gemini_key else "API Key cleared. Offline fallback AI mode is active."
            self.show_dialog("API Configuration", msg)
            
        self.key_dialog = MDDialog(
            title="Gemini API Configuration",
            type="custom",
            content_cls=box,
            buttons=[
                MDRaisedButton(
                    text="Cancel",
                    md_bg_color=(0.22, 0.22, 0.26, 1.0) if is_dark else (0.9, 0.91, 0.94, 1.0),
                    text_color=(0.95, 0.95, 0.98, 1.0) if is_dark else (0.1, 0.1, 0.12, 1.0),
                    on_release=lambda x: self.key_dialog.dismiss()
                ),
                MDRaisedButton(
                    text="Save Key",
                    on_release=save_key,
                    md_bg_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0),
                    text_color=(0.08, 0.08, 0.1, 1.0) if is_dark else (1.0, 1.0, 1.0, 1.0)
                )
            ]
        )
        self.key_dialog.open()

    # ==================== UTILITY POPUPS ====================
    def show_dialog(self, title, text, on_dismiss=None):
        is_dark = (self.theme_cls.theme_style == "Dark")
        def handle_dismiss(x):
            dialog.dismiss()
            if on_dismiss:
                on_dismiss()
        dialog = MDDialog(
            title=title,
            text=text,
            buttons=[MDRaisedButton(
                text="Close",
                md_bg_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0),
                text_color=(0.08, 0.08, 0.1, 1.0) if is_dark else (1, 1, 1, 1),
                on_release=handle_dismiss
            )]
        )
        dialog.open()

    def go_back_to_main(self):
        self.root.transition.direction = "right"
        self.root.current = "main_screen"
        # Resume automatic live scanning
        self.scan_paused = False
        self.is_scanning_frame = False

    def show_medication_details(self, med, from_scan=False):
        """Constructs the medication details screen with translation, comparison, and AI integration."""
        self.current_med = med
        if not from_scan:
            self._record_history(med, source="Viewed")
        self._sync_details_bookmark_icon()
        
        # Load user preferred language selected on login/settings
        preferred_lang = getattr(self, "preferred_language", "English")
        self.current_language = preferred_lang
        self.populate_language_chips()
        
        # Immediately transition to details screen and reset scroll to top
        if self.root.current != "details_screen":
            self.root.transition.direction = "left"
            self.root.current = "details_screen"
        if hasattr(self.root, "ids") and "details_scroll" in self.root.ids:
            self.root.ids.details_scroll.scroll_y = 1
            
        # Immediately display local details
        self._show_details_dialog(med)
        
        # Automatically translate in the background if needed
        if self.current_language != "English":
            self.translate_current_medicine(self.current_language)
            
        # If online and no image_url, resolve it in background in parallel
        if self.is_online and not med.get("image_url"):
            threading.Thread(target=self._resolve_med_image_thread, args=(med,), daemon=True).start()

    def populate_language_chips(self):
        if not hasattr(self.root, 'ids') or 'language_chips_container' not in self.root.ids:
            return
        container = self.root.ids.language_chips_container
        container.clear_widgets()
        
        languages = [
            ("English", "English"),
            ("Japanese", "Japanese"),
            ("French", "French"),
            ("Spanish", "Spanish"),
            ("German", "German"),
            ("Korean", "Korean"),
            ("Hindi", "Hindi"),
            ("Nepali", "Nepali"),
            ("Chinese", "Chinese")
        ]
        
        for name, label in languages:
            is_active = (name == self.current_language)
            chip = CountryChip(
                text=label,
                active=is_active,
                on_select=lambda val, n=name: self.select_language_chip(n)
            )
            container.add_widget(chip)

    def select_language_chip(self, lang_name):
        self.current_language = lang_name
        self.populate_language_chips()
        self.translate_current_medicine(lang_name)

    def translate_current_medicine(self, target_lang):
        """Translates the active medicine details to the target language and rerenders."""
        if not hasattr(self, 'current_med') or not self.current_med:
            return
        
        # If English, just restore original and render
        if target_lang == "English":
            self._show_details_dialog(self.current_med)
            return
            
        # Check cache first
        med_id = self.current_med.get("name", "")
        cache_key = f"{med_id}_{target_lang}"
        if hasattr(self, 'translation_cache') and cache_key in self.translation_cache:
            self._show_details_dialog(self.translation_cache[cache_key])
            return
            
        # Show loader in details container
        container = self.root.ids.details_info_container
        container.clear_widgets()
        
        from kivymd.uix.label import MDLabel
        container.add_widget(MDLabel(
            text=f"Translating details to {target_lang} using AI...",
            halign="center",
            theme_text_color="Secondary",
            size_hint_y=None,
            height=dp(100)
        ))
        
        import threading
        
        def run_translation():
            try:
                med = self.current_med.copy()
                api_key = self.gemini_key
                
                fields_to_translate = []
                idx_map = {}
                current_idx = 1
                
                for field in ["uses", "benefits", "dosage", "warnings", "online_description"]:
                    val = med.get(field)
                    if val:
                        fields_to_translate.append((current_idx, field, val))
                        idx_map[current_idx] = (field, isinstance(val, list))
                        current_idx += 1
                
                if fields_to_translate:
                    combined_lines = []
                    for idx, field, val in fields_to_translate:
                        if isinstance(val, list):
                            val_str = "\n".join(val)
                        else:
                            val_str = str(val)
                        combined_lines.append(f"###{idx}###")
                        combined_lines.append(val_str)
                    
                    combined_text = "\n".join(combined_lines)
                    translated_text = ai_helper.translate_text(combined_text, target_lang, api_key)
                    
                    if not translated_text.startswith("[Translation Offline"):
                        import re
                        parts = re.split(r'###\s*(\d+)\s*###', translated_text)
                        
                        parsed_translations = {}
                        temp_idx = None
                        for part in parts:
                            if not part:
                                continue
                            if part.strip().isdigit():
                                temp_idx = int(part.strip())
                            elif temp_idx is not None:
                                parsed_translations[temp_idx] = part.strip()
                        
                        for idx, (field_name, is_list) in idx_map.items():
                            translated_val = parsed_translations.get(idx)
                            if translated_val:
                                if is_list:
                                    med[field_name] = [line.strip().lstrip('•-* ').strip() for line in translated_val.split("\n") if line.strip()]
                                else:
                                    med[field_name] = translated_val
                
                # Cache it
                if not hasattr(self, 'translation_cache'):
                    self.translation_cache = {}
                self.translation_cache[cache_key] = med
                
                # Render on main thread
                Clock.schedule_once(lambda dt: self._show_details_dialog(med), 0)
            except Exception as e:
                print(f"Error in translation thread: {e}")
                # Fallback to original
                Clock.schedule_once(lambda dt: self._show_details_dialog(self.current_med), 0)
                
        threading.Thread(target=run_translation, daemon=True).start()

    def _resolve_med_image_thread(self, med):
        import online_resolver
        # Try to search globally online for this specific medicine name
        online_data = online_resolver.search_medicine_globally_online(med["name"])
        if online_data and online_data.get("image_url"):
            img_url = online_data["image_url"]
        else:
            img_url = ""
            # Try searching by generic name
            generic = med.get("generic_name", "")
            if generic:
                online_data = online_resolver.search_medicine_globally_online(generic)
                if online_data and online_data.get("image_url"):
                    img_url = online_data["image_url"]
                    
        # Update active medicine reference and cache if found
        if img_url:
            def update_image_ui(dt):
                med["image_url"] = img_url
                cache_key_prefix = f"{med.get('name', '')}_"
                if hasattr(self, 'translation_cache'):
                    for k, cached_med in self.translation_cache.items():
                        if k.startswith(cache_key_prefix):
                            cached_med["image_url"] = img_url
                
                # If the user is still viewing this medicine, update the image widget directly
                if hasattr(self, 'current_med') and self.current_med and self.current_med.get("name") == med.get("name"):
                    self.current_med["image_url"] = img_url
                    img_card = self.root.ids.details_image_card
                    self.root.ids.details_image.source = img_url
                    img_card.height = dp(220)
                    img_card.opacity = 1
                    img_card.disabled = False
            Clock.schedule_once(update_image_ui, 0)

    def _show_details_dialog(self, med):
        # Sync image_url from self.current_med if it was resolved in parallel in the background thread
        if hasattr(self, 'current_med') and self.current_med and self.current_med.get("name") == med.get("name"):
            if "image_url" in self.current_med and self.current_med["image_url"]:
                med["image_url"] = self.current_med["image_url"]

        is_dark = (self.theme_cls.theme_style == "Dark")

        # 1. Update basic text labels
        self.root.ids.details_title.text = med.get("name", "Unknown Medicine")
        self.root.ids.details_subtitle.text = f"Active: {med.get('generic_name', med.get('active_ingredients', 'Not Specified'))}"
        
        country = med.get("country", "")
        category = med.get("category", "General")
        self.root.ids.details_meta.text = f"{country.upper()}   |   {category.upper()}" if country else category.upper()
        
        # 2. Toggle image card visibility
        img_card = self.root.ids.details_image_card
        if med.get("image_url"):
            self.root.ids.details_image.source = med["image_url"]
            img_card.height = dp(220)
            img_card.opacity = 1
            img_card.disabled = False
        else:
            self.root.ids.details_image.source = ""
            img_card.height = 0
            img_card.opacity = 0
            img_card.disabled = True
            
        # 3. Dynamic Section Rendering (removes empty categories and blank spaces)
        container = self.root.ids.details_info_container
        container.clear_widgets()
        
        def add_clean_section(title, icon, content):
            if not content:
                return
            
            # Format list types
            if isinstance(content, list):
                content = "\n".join([f"• {item}" for item in content if item.strip()])
            content = str(content).strip()
            
            # Skip empty placeholders
            if content.lower() in ["", "none listed.", "not specified", "refer to product package for details."]:
                return
                
            # Create a horizontal card container
            card = NonBlockingCard(
                orientation='horizontal',
                size_hint_y=None,
                padding=[0, 0, dp(14), 0], # flush left edge
                spacing=dp(12),
                radius=[dp(12)] * 4,
                md_bg_color=(0.13, 0.13, 0.15, 1) if is_dark else (1, 1, 1, 1),
                line_color=(0.22, 0.22, 0.26, 1) if is_dark else (0.9, 0.91, 0.94, 1),
                elevation=1
            )
            card.bind(minimum_height=card.setter('height'))
            
            # Map sections to distinct theme colors
            if is_dark:
                color_map = {
                    "primary indications & uses": (0.85, 0.65, 0.13, 1.0), # Gold
                    "key benefits": (0.92, 0.3, 0.36, 1.0),                # Bright Crimson
                    "dosage & directions": (0.85, 0.65, 0.13, 1.0),        # Gold
                    "precautions": (0.92, 0.3, 0.36, 1.0),                 # Bright Crimson
                    "online registry summary": (0.85, 0.65, 0.13, 1.0)     # Gold
                }
            else:
                color_map = {
                    "primary indications & uses": (1.0, 0.42, 0.36, 1.0),
                    "key benefits": (0.1, 0.45, 0.85, 1.0),
                    "dosage & directions": (1.0, 0.6, 0.2, 1),
                    "precautions": (0.15, 0.65, 0.3, 1),
                    "online registry summary": (0.1, 0.45, 0.85, 1.0)
                }
            accent_color = color_map.get(title.lower(), (0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0))
            
            accent_bar = MDBoxLayout(
                size_hint=(None, 1),
                width=dp(4),
                md_bg_color=accent_color,
                radius=[dp(12), 0, 0, dp(12)]
            )
            
            content_layout = MDBoxLayout(
                orientation='vertical',
                padding=[0, dp(12), 0, dp(12)],
                spacing=dp(6),
                size_hint_y=None
            )
            content_layout.bind(minimum_height=content_layout.setter('height'))
            
            header_layout = MDBoxLayout(
                orientation='horizontal',
                spacing=dp(8),
                size_hint_y=None,
                height=dp(24)
            )
            
            from kivymd.uix.label import MDIcon
            icon_widget = MDIcon(
                icon=icon,
                theme_text_color="Custom",
                text_color=accent_color,
                font_size="20sp",
                size_hint=(None, None),
                size=(dp(24), dp(24))
            )
            
            header_lbl = MDLabel(
                text=title.upper(),
                font_style="Subtitle2",
                theme_text_color="Custom",
                text_color=accent_color,
                bold=True,
                size_hint_y=None,
                height=dp(24),
                valign="middle"
            )
            
            header_layout.add_widget(icon_widget)
            header_layout.add_widget(header_lbl)
            content_layout.add_widget(header_layout)
            
            lbl = MDLabel(
                text=content,
                font_style="Body2",
                theme_text_color="Custom",
                text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                markup=True,
                size_hint_y=None
            )
            lbl.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
            lbl.bind(texture_size=lambda inst, size: setattr(inst, 'height', size[1]))
            content_layout.add_widget(lbl)
            
            card.add_widget(accent_bar)
            card.add_widget(content_layout)
            
            container.add_widget(card)

        # Build clean segments using KivyMD vector icon names instead of raw Unicode emojis
        add_clean_section("Primary Indications & Uses", "medical-bag", med.get("uses"))
        add_clean_section("Key Benefits", "star-circle", med.get("benefits"))
        add_clean_section("Dosage & Directions", "text-box-check", med.get("dosage"))
        add_clean_section("Precautions", "alert-box", med.get("precautions"))
        
        # Format warnings separately with a warning red outline and dark-red background
        warnings = med.get("warnings")
        if warnings:
            if isinstance(warnings, list):
                warnings = "\n".join([f"• {w}" for w in warnings if w.strip()])
            warnings = str(warnings).strip()
            if warnings.lower() not in ["", "none listed.", "not specified"]:
                warn_card = NonBlockingCard(
                    orientation='horizontal',
                    size_hint_y=None,
                    padding=[0, 0, dp(14), 0],
                    spacing=dp(12),
                    radius=[dp(12)] * 4,
                    md_bg_color=(0.22, 0.1, 0.1, 1.0) if is_dark else (1.0, 0.94, 0.94, 1.0),
                    line_color=(0.55, 0.2, 0.22, 1) if is_dark else (0.95, 0.8, 0.8, 1),
                    elevation=1
                )
                warn_card.bind(minimum_height=warn_card.setter('height'))
                
                accent_bar = MDBoxLayout(
                    size_hint=(None, 1),
                    width=dp(4),
                    md_bg_color=(0.9, 0.25, 0.25, 1),
                    radius=[dp(12), 0, 0, dp(12)]
                )
                
                content_layout = MDBoxLayout(
                    orientation='vertical',
                    padding=[0, dp(12), 0, dp(12)],
                    spacing=dp(6),
                    size_hint_y=None
                )
                content_layout.bind(minimum_height=content_layout.setter('height'))
                
                header_layout = MDBoxLayout(
                    orientation='horizontal',
                    spacing=dp(8),
                    size_hint_y=None,
                    height=dp(24)
                )
                
                from kivymd.uix.label import MDIcon
                icon_widget = MDIcon(
                    icon="alert-octagon",
                    theme_text_color="Custom",
                    text_color=(0.95, 0.35, 0.35, 1),
                    font_size="20sp",
                    size_hint=(None, None),
                    size=(dp(24), dp(24))
                )
                
                header_lbl = MDLabel(
                    text="WARNINGS & PRECAUTIONS",
                    font_style="Subtitle2",
                    theme_text_color="Custom",
                    text_color=(0.95, 0.35, 0.35, 1),
                    bold=True,
                    size_hint_y=None,
                    height=dp(24),
                    valign="middle"
                )
                header_layout.add_widget(icon_widget)
                header_layout.add_widget(header_lbl)
                content_layout.add_widget(header_layout)
                
                lbl = MDLabel(
                    text=warnings,
                    font_style="Body2",
                    theme_text_color="Custom",
                    text_color=(0.98, 0.86, 0.86, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                    markup=True,
                    size_hint_y=None
                )
                lbl.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
                lbl.bind(texture_size=lambda inst, size: setattr(inst, 'height', size[1]))
                content_layout.add_widget(lbl)
                
                warn_card.add_widget(accent_bar)
                warn_card.add_widget(content_layout)
                
                container.add_widget(warn_card)
                
        # Wikipedia summary panel
        add_clean_section("Online Registry Summary", "web", med.get("online_description"))

        # Price, shop action, and Ask AI Consultant panel
        price = med.get("price")
        shop_link = med.get("shop_link")
        price_card = NonBlockingCard(
            orientation='vertical',
            size_hint_y=None,
            padding=dp(14),
            spacing=dp(10),
            radius=[dp(12)] * 4,
            md_bg_color=(0.14, 0.14, 0.18, 1.0) if is_dark else (0.93, 0.96, 1.0, 0.5),
            line_color=(0.85, 0.65, 0.13, 0.4) if is_dark else (0.8, 0.9, 1.0, 1.0),
            elevation=1
        )
        price_card.bind(minimum_height=price_card.setter('height'))
        
        if price:
            price_lbl = MDLabel(
                text=f"[b]Suggested Price:[/b]  {price}",
                font_style="Subtitle2",
                theme_text_color="Custom",
                text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                markup=True,
                size_hint_y=None,
                height=dp(24)
            )
            price_card.add_widget(price_lbl)
            
        if shop_link:
            btn = MDRaisedButton(
                text="Find / Buy Online",
                md_bg_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0),
                text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
                bold=True,
                size_hint_x=1,
                on_release=lambda x: webbrowser.open(shop_link)
            )
            price_card.add_widget(btn)

        ai_btn = MDRaisedButton(
            text="Ask AI Pharmacist About This Medicine",
            md_bg_color=(0.76, 0.12, 0.18, 1.0),
            text_color=(1, 1, 1, 1),
            bold=True,
            size_hint_x=1,
            on_release=lambda x, m=med: self.ask_ai_about_med(m)
        )
        price_card.add_widget(ai_btn)
        container.add_widget(price_card)

        # 3.5. Compare with Home Country Alternatives
        home_c = getattr(self, "home_country", "USA")
        
        comp_card = NonBlockingCard(
            orientation='vertical',
            size_hint_y=None,
            padding=dp(14),
            spacing=dp(12),
            radius=[dp(12)] * 4,
            md_bg_color=(0.13, 0.13, 0.15, 1) if is_dark else (1, 1, 1, 1),
            line_color=(0.22, 0.22, 0.26, 1) if is_dark else (0.9, 0.91, 0.94, 1),
            elevation=1
        )
        comp_card.bind(minimum_height=comp_card.setter('height'))
        
        header = MDBoxLayout(
            orientation='horizontal',
            spacing=dp(8),
            size_hint_y=None,
            height=dp(32)
        )
        
        from kivymd.uix.label import MDIcon
        comp_icon = MDIcon(
            icon="scale-balance",
            theme_text_color="Custom",
            text_color=(0.92, 0.3, 0.36, 1.0) if is_dark else (0.1, 0.45, 0.85, 1.0),
            font_size="20sp",
            size_hint=(None, None),
            size=(dp(24), dp(24)),
            pos_hint={"center_y": 0.5}
        )
        
        comp_title = MDLabel(
            text="COMPARE EQUIVALENTS",
            font_style="Subtitle2",
            theme_text_color="Custom",
            text_color=(0.92, 0.3, 0.36, 1.0) if is_dark else (0.1, 0.45, 0.85, 1.0),
            bold=True,
            size_hint_y=None,
            height=dp(32),
            valign="middle"
        )
        
        header.add_widget(comp_icon)
        header.add_widget(comp_title)
        comp_card.add_widget(header)
        
        selector_layout = MDBoxLayout(
            orientation='horizontal',
            spacing=dp(10),
            size_hint_y=None,
            height=dp(38),
            pos_hint={"center_x": 0.5}
        )
        
        selector_lbl = MDLabel(
            text="Compare with country:",
            font_style="Caption",
            theme_text_color="Custom",
            text_color=(0.7, 0.72, 0.78, 1) if is_dark else (0.4, 0.4, 0.45, 1),
            size_hint_x=0.55,
            valign="middle"
        )
        
        dropdown_btn = MDRaisedButton(
            text=f"{home_c}  >",
            text_color=(0.08, 0.08, 0.1, 1) if is_dark else (1, 1, 1, 1),
            md_bg_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0),
            bold=True,
            size_hint_x=0.45,
            pos_hint={"center_y": 0.5}
        )
        dropdown_btn.bind(on_release=lambda x: self.open_detail_comparison_menu(dropdown_btn, med))
        
        selector_layout.add_widget(selector_lbl)
        selector_layout.add_widget(dropdown_btn)
        comp_card.add_widget(selector_layout)
        
        category = med.get("category", "Pain Reliever")
        standard_categories = ["Pain Reliever", "Cold & Flu", "Digestive Health", "Allergy", "First Aid", "Supplements"]
        matched_cat = None
        for cat in standard_categories:
            if cat.lower() in category.lower():
                matched_cat = cat
                break
        
        if not matched_cat:
            desc_text = (str(med.get("uses", "")) + " " + str(med.get("name", "")) + " " + str(med.get("generic_name", ""))).lower()
            if "pain" in desc_text or "fever" in desc_text or "headache" in desc_text or "analgesic" in desc_text or "ロキソニン" in desc_text:
                matched_cat = "Pain Reliever"
            elif "cold" in desc_text or "flu" in desc_text or "cough" in desc_text or "congest" in desc_text:
                matched_cat = "Cold & Flu"
            elif "stomach" in desc_text or "acid" in desc_text or "digest" in desc_text or "laxative" in desc_text or "diarrhea" in desc_text or "nausea" in desc_text:
                matched_cat = "Digestive Health"
            elif "allergy" in desc_text or "histamine" in desc_text or "allergic" in desc_text or "runny nose" in desc_text:
                matched_cat = "Allergy"
                
        if not matched_cat:
            matched_cat = "Pain Reliever"
            
        import med_database
        equivalents = med_database.get_medicines_by_filters(country=home_c, category=matched_cat)
        equivalents = [eq for eq in equivalents if eq.get("name") != med.get("name")]
        
        if equivalents:
            intro_lbl = MDLabel(
                text=f"Equivalents in [b]{home_c}[/b] for [i]{matched_cat}[/i]:",
                font_style="Caption",
                theme_text_color="Custom",
                text_color=(0.7, 0.72, 0.78, 1) if is_dark else (0.4, 0.4, 0.45, 1),
                markup=True,
                size_hint_y=None,
                height=dp(20)
            )
            comp_card.add_widget(intro_lbl)
            
            for eq in equivalents:
                eq_item = NonBlockingCard(
                    orientation='horizontal',
                    size_hint_y=None,
                    height=dp(56),
                    padding=[dp(10), dp(6), dp(10), dp(6)],
                    spacing=dp(10),
                    radius=[dp(8)] * 4,
                    md_bg_color=(0.18, 0.18, 0.22, 1.0) if is_dark else (0.96, 0.97, 0.98, 1.0),
                    line_color=(0.28, 0.28, 0.32, 1) if is_dark else (0.9, 0.91, 0.94, 1),
                    ripple_behavior=True,
                    on_release=lambda x, m=eq: self.show_medication_details(m)
                )
                
                eq_info = MDBoxLayout(
                    orientation='vertical',
                    size_hint_x=0.82,
                    spacing=dp(2)
                )
                eq_name = MDLabel(
                    text=eq.get("name"),
                    font_style="Subtitle2",
                    bold=True,
                    theme_text_color="Custom",
                    text_color=(0.95, 0.95, 0.98, 1) if is_dark else (0.1, 0.1, 0.12, 1),
                    shorten=True
                )
                eq_generic = MDLabel(
                    text=eq.get("generic_name"),
                    font_style="Caption",
                    theme_text_color="Custom",
                    text_color=(0.68, 0.7, 0.75, 1) if is_dark else (0.4, 0.4, 0.45, 1),
                    shorten=True
                )
                eq_info.add_widget(eq_name)
                eq_info.add_widget(eq_generic)
                
                chevron = MDIcon(
                    icon="chevron-right",
                    theme_text_color="Custom",
                    text_color=(0.85, 0.65, 0.13, 1.0) if is_dark else (1.0, 0.42, 0.36, 1.0),
                    font_size="24sp",
                    size_hint_x=None,
                    width=dp(26),
                    pos_hint={"center_y": 0.5}
                )
                
                eq_item.add_widget(eq_info)
                eq_item.add_widget(chevron)
                comp_card.add_widget(eq_item)
        else:
            no_eq_lbl = MDLabel(
                text=f"No equivalent medicines found in [b]{home_c}[/b] for category [i]{matched_cat}[/i].",
                font_style="Caption",
                theme_text_color="Custom",
                text_color=(0.68, 0.7, 0.75, 1) if is_dark else (0.4, 0.4, 0.45, 1),
                markup=True,
                size_hint_y=None,
                height=dp(36)
            )
            no_eq_lbl.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
            no_eq_lbl.bind(texture_size=lambda inst, size: setattr(inst, 'height', size[1]))
            comp_card.add_widget(no_eq_lbl)
            
        container.add_widget(comp_card)

        # 4. Transition screen manager
        if self.root.current != "details_screen":
            self.root.transition.direction = "left"
            self.root.current = "details_screen"


if __name__ == '__main__':
    PharmaGlobeApp().run()
