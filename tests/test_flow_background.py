"""The night-sky field, the glass that sits on it and the colour system.

These pin the things that are easy to break by accident: the field stays the
night indigo of the design, dark is the default and light is a choice, each
sport keeps its one colour, done / planned / missed keep their three looks,
text stays readable over the lightest and darkest point of the field, there is
always a way to stop the motion, and every route to "no glass" lands on the
same opaque set.
"""
from __future__ import annotations

import colorsys
import re
import unittest

from app import main


def _rgb(value: str) -> tuple[float, float, float, float]:
    value = value.strip()
    if value.startswith("#"):
        h = value[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = re.fullmatch(r"rgba?\(([^)]+)\)", value)
    if not m:
        raise ValueError(value)
    parts = [float(p) for p in m.group(1).split(",")]
    return (parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else 1.0)


def _over(top: tuple[float, float, float, float], under: tuple[float, float, float]) -> tuple[float, float, float]:
    a = top[3]
    return tuple(top[i] * a + under[i] * (1 - a) for i in range(3))  # type: ignore[return-value]


def _lum(c: tuple[float, ...]) -> float:
    def lin(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])


def _contrast(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class FlowBackgroundTests(unittest.TestCase):
    def setUp(self) -> None:
        self.html = (main.STATIC_DIR / "index.html").read_text()
        style = self.html[self.html.index("<style>"):self.html.index("</style>")]
        # Dark is the base set. Light is that set with :root.light laid over it.
        light_at = style.index(":root.light{")
        self.dark = self._tokens(style[style.index(":root{"):light_at])
        self.light = {**self.dark, **self._tokens(style[light_at:style.index(":root.solid{")])}
        self.style = style
        self.script = self.html[self.html.rindex("<script>"):]

    @staticmethod
    def _tokens(css: str) -> dict[str, str]:
        return {name: value.strip() for name, value in re.findall(r"(--[a-z0-9-]+):([^;}]+)", css)}

    @staticmethod
    def _value(tokens: dict[str, str], name: str) -> str:
        """A token's value with var() references followed to the end."""
        value = tokens[name]
        for _ in range(8):
            ref = re.fullmatch(r"var\((--[a-z0-9-]+)\)", value)
            if not ref:
                break
            value = tokens[ref.group(1)]
        return value

    def _media(self, query: str) -> str:
        block = self.style[self.style.index(query):]
        return block[:block.index("\n  }\n")]

    # -- the field ---------------------------------------------------------

    def test_the_canvas_is_first_in_the_body_and_hidden_from_readers(self) -> None:
        body = self.html[self.html.index("<body>") + len("<body>"):]
        self.assertTrue(body.lstrip().startswith('<canvas id="flow" aria-hidden="true"></canvas>'))

    def test_the_canvas_is_never_faded_or_transformed_in_css(self) -> None:
        # iPhone Safari drops frames or goes black when a WebGL canvas is
        # transformed or faded by CSS. All movement happens in the shader.
        rule = re.search(r"#flow\{([^}]*)\}", self.style)
        self.assertIsNotNone(rule)
        for banned in ("opacity", "transform", "animation", "transition", "filter"):
            self.assertNotIn(banned, rule.group(1))
        self.assertIn("pointer-events:none", rule.group(1))
        self.assertIn("z-index:-1", rule.group(1))

    def test_the_field_is_the_night_indigo_and_light_is_its_pale_twin(self) -> None:
        self.assertEqual(self.dark["--field"], "linear-gradient(180deg,#0A1030 0%,#131A42 50%,#1D2356 100%)")
        self.assertEqual((self.dark["--flow-lo"], self.dark["--flow-hi"]), ("#0A1030", "#1D2356"))
        self.assertEqual(self.dark["--bg"], "#0A1030")
        for theme, tokens in (("dark", self.dark), ("light", self.light)):
            for name in ("--flow-lo", "--flow-hi", "--bg"):
                r, g, b, _ = _rgb(tokens[name])
                # Indigo: blue leads, and the colour is never a neutral grey in the dark.
                self.assertGreaterEqual(b, max(r, g), f"{theme} {name} {tokens[name]}")
                lum = _lum((r, g, b))
                if theme == "dark":
                    self.assertLess(lum, 0.03, f"{name} {tokens[name]}")
                    self.assertGreater(b - r, 30, f"{name} {tokens[name]}")
                else:
                    self.assertGreater(lum, 0.7, f"{name} {tokens[name]}")
        # The still field is painted from the token, and the shader takes its
        # two ends from the same tokens.
        self.assertIn("body::before{", self.style)
        self.assertRegex(self.style, r"body::before\{[^}]*background:var\(--field\)")
        self.assertIn('"--flow-lo"', self.script)
        self.assertIn('"--flow-hi"', self.script)

    def test_stars_and_a_ridgeline_sit_behind_everything_as_decoration(self) -> None:
        body = self.html[self.html.index("<body>"):]
        sky = body[body.index('<div class="sky" aria-hidden="true">'):][:900]
        self.assertLess(body.index('<canvas id="flow"'), body.index('<div class="sky"'))
        self.assertLess(body.index('<div class="sky"'), body.index("<header>"))
        self.assertIn('class="stars"', sky)
        self.assertIn('class="ridge"', sky)
        rule = re.search(r"\n\s*\.sky\{([^}]*)\}", self.style)
        self.assertIsNotNone(rule)
        self.assertIn("pointer-events:none", rule.group(1))
        self.assertIn("z-index:-1", rule.group(1))
        self.assertEqual(self.dark["--ridge-op"], ".6")
        # No stars on the pale field: they would be dark specks.
        self.assertEqual(self.light["--star-op"], "0")

    def test_the_engine_stops_when_nobody_is_looking(self) -> None:
        engine = self.html[self.html.index("const Flow=(()=>{"):]
        engine = engine[:engine.index("\n})();") + 6]
        for needed in ('"visibilitychange"', '"pagehide"', '"webglcontextlost"',
                       '"webglcontextrestored"', "(prefers-reduced-motion: reduce)",
                       'powerPreference:"low-power"'):
            self.assertIn(needed, engine)
        # Nothing in the shader or the loop is random: a still frame is repeatable.
        self.assertNotIn("Math.random", engine)

    def test_auto_style_follows_the_session(self) -> None:
        self.assertIn("Flow.sport(flowSportFor(_woSessions));", self.html)
        self.assertIn("function flowSportFor(sessions){", self.html)

    # -- the control (WCAG 2.2.2: moving content needs a way to stop it) ----

    def test_the_background_sheet_can_stop_and_hide_the_motion(self) -> None:
        self.assertIn('id="flow-btn"', self.html[self.html.index("<header>"):self.html.index("</header>")])
        sheet = self.html[self.html.index('id="flow-overlay"'):]
        sheet = sheet[:sheet.index("</div>\n</div>\n") if "</div>\n</div>\n" in sheet else 3000]
        for value in ("auto", "water", "wind", "cloud", "plain"):
            self.assertIn(f'data-v="{value}"', sheet)
        self.assertIn('id="bg-motion"', sheet)
        self.assertIn('data-v="off"', sheet)
        self.assertIn('id="bg-glass"', sheet)
        self.assertIn('data-v="solid"', sheet)

    def test_the_sheet_copy_is_plain(self) -> None:
        sheet = self.html[self.html.index('id="flow-overlay"'):][:2400]
        self.assertNotIn("—", sheet)

    # -- glass off -----------------------------------------------------------

    def test_every_way_of_turning_glass_off_lands_on_the_opaque_set(self) -> None:
        solid = self.style[self.style.index(":root.solid{"):]
        solid = solid[:solid.index("}")]
        contrast = self._media("@media(prefers-contrast:more){")
        reduced = self._media("@media(prefers-reduced-transparency:reduce){")
        for block in (solid, contrast, reduced):
            for needed in ("--surface:var(--solid)", "--surface2:var(--solid2)", "--surface3:var(--solid3)",
                           "--raise:var(--solid3)", "--card-grad:none", "--card-edge:var(--line2)",
                           "--glass:var(--glass-solid)", "--glass-lg:var(--glass-solid)",
                           "--blur:none", "--blur-lg:none", "--blur-edge:none",
                           "--scrim:var(--bg)", "--edge:var(--bg)",
                           "--card-shadow:var(--card-shadow-flat)"):
                self.assertIn(needed, block)
        self.assertIn("#flow{display:none;}", contrast)
        self.assertIn(".sky{display:none;}", contrast)

    def test_the_glass_choice_is_applied_before_first_paint(self) -> None:
        head = self.html[:self.html.index("<style>")]
        self.assertIn('localStorage.getItem("glass")==="solid"', head)

    def test_sheets_are_solid(self) -> None:
        rule = re.search(r"\n\s*\.sheet\{([^}]*)\}", self.style)
        self.assertIsNotNone(rule)
        for needed in ("--surface:var(--solid)", "--surface2:var(--solid2)", "--surface3:var(--solid3)"):
            self.assertIn(needed, rule.group(1))

    def test_content_cards_are_tinted_never_blurred(self) -> None:
        rule = re.search(r"\n\s*\.card\{([^}]*)\}", self.style)
        self.assertIsNotNone(rule)
        self.assertIn("background:var(--surface)", rule.group(1))
        self.assertNotIn("backdrop-filter", rule.group(1))

    def test_a_card_is_the_glass_recipe_of_the_design(self) -> None:
        self.assertEqual(self.dark["--card-a"], "rgba(110,132,226,.42)")
        self.assertEqual(self.dark["--card-b"], "rgba(84,96,190,.30)")
        self.assertEqual(self.dark["--card-grad"], "linear-gradient(135deg,var(--card-a),var(--card-b))")
        self.assertEqual(self.dark["--card-edge"], "rgba(160,180,255,.42)")
        self.assertEqual(self.dark["--card-shadow"], "inset 0 1px 0 rgba(255,255,255,.22),0 8px 24px rgba(4,7,28,.4)")
        for selector in (".card", ".glass"):
            rule = re.search(r"\n\s*" + re.escape(selector) + r"\{([^}]*)\}", self.style)
            self.assertIsNotNone(rule, selector)
            for needed in ("background-image:var(--card-grad)", "border:1.5px solid var(--card-edge)",
                           "box-shadow:var(--card-shadow)", "border-radius:var(--r)"):
                self.assertIn(needed, rule.group(1), selector)
        # Card corners stay in the 18 to 22 px band.
        self.assertEqual((self.dark["--r"], self.dark["--r-md"]), ("22px", "18px"))

    def test_the_coach_view_does_not_fade_an_ancestor_of_its_glass(self) -> None:
        self.assertNotIn("main.view-in{animation", self.style)
        self.assertIn("main.view-in:not(#main-coach)", self.style)

    # -- theme: the night sky unless the athlete picks light --------------------

    def test_dark_is_the_default_whatever_the_system_says(self) -> None:
        self.assertNotIn("prefers-color-scheme", self.html)
        root = self.style[self.style.index(":root{"):][:40]
        self.assertIn("color-scheme:dark;", root)
        self.assertIn(":root.light{color-scheme:light;", self.style)
        # The old opt-in dark class is gone: nothing may still key off it.
        self.assertNotIn(":root.dark", self.style)
        self.assertNotIn('classList.contains("dark")', self.script)
        self.assertNotIn('classList.toggle("dark"', self.script)

    def test_the_theme_choice_is_applied_before_first_paint(self) -> None:
        head = self.html[:self.html.index("<style>")]
        self.assertIn('localStorage.getItem("appTheme")==="light"', head)
        self.assertIn('document.documentElement.classList.add("light")', head)
        self.assertIn('id="theme-meta" content="#0A1030"', head)
        # Settings writes the same key the head script reads.
        self.assertIn('localStorage.setItem("appTheme",light?"light":"dark")', self.script)
        self.assertIn('document.documentElement.classList.toggle("light",light)', self.script)

    def test_settings_offers_light_and_dark(self) -> None:
        sheet = self.html[self.html.index('id="flow-overlay"'):][:2400]
        self.assertIn('id="flow-title">Settings<', sheet)
        seg = sheet[sheet.index('id="app-theme"'):][:260]
        self.assertIn('data-v="light"', seg)
        self.assertIn('data-v="dark"', seg)
        # Dark is the default, so it is offered first.
        self.assertLess(seg.index('data-v="dark"'), seg.index('data-v="light"'))

    def test_the_no_glass_routes_also_win_in_light(self) -> None:
        # :root.light outranks a bare :root, so each opaque block names it too.
        for query in ("@media(prefers-contrast:more){", "@media(prefers-reduced-transparency:reduce){"):
            block = self.style[self.style.index(query):][:120]
            self.assertIn(":root,:root.light{", block)

    # -- one colour per sport, three session states ------------------------------

    SPORTS = {"swim": "#7CB7FF", "bike": "#FFA14A", "run": "#63E2A9", "lift": "#C4A7FF"}

    def test_each_sport_has_its_one_colour_in_both_themes(self) -> None:
        for sport, colour in self.SPORTS.items():
            # The fill is the same bright tone on both fields.
            self.assertEqual(self.dark[f"--{sport}"], colour)
            self.assertEqual(self.light[f"--{sport}"], colour)
            self.assertEqual(self.dark[f"--{sport}-line"], colour)
            # On the pale field the stroke deepens but keeps its hue.
            bright = colorsys.rgb_to_hsv(*[v / 255 for v in _rgb(colour)[:3]])[0]
            deep = colorsys.rgb_to_hsv(*[v / 255 for v in _rgb(self.light[f"--{sport}-line"])[:3]])[0]
            self.assertLess(min(abs(bright - deep), 1 - abs(bright - deep)), 0.06, sport)
        self.assertEqual(self._value(self.dark, "--ring-sleep"), self.SPORTS["swim"])
        self.assertEqual(self._value(self.dark, "--ring-ready"), self.SPORTS["run"])
        self.assertEqual(self._value(self.dark, "--ring-train"), self.SPORTS["bike"])

    def test_sport_classes_set_the_three_sport_properties(self) -> None:
        for selector, sport in ((".sport-swim", "swim"), (".sport-bike,.sport-brick", "bike"),
                                (".sport-run", "run"), (".sport-lift,.sport-strength", "lift")):
            self.assertIn(f"{selector}{{--sport:var(--{sport});--sport-line:var(--{sport}-line);"
                          f"--sport-tint:var(--{sport}-tint);}}", self.style)
        self.assertIn(".sport-other{", self.style)
        self.assertIn('function sportCls(v){ return "sport-"+sportKey(v); }', self.script)

    def test_a_sport_colour_is_never_built_from_text_the_page_was_sent(self) -> None:
        # The class comes from a fixed list, so a sport name can never inject one.
        self.assertNotIn("sport-${", self.script)
        self.assertIn('function sportKey(v){ const k=SPORT_KEYS[String(v??"").trim().toLowerCase()]; return k||"other"; }',
                      self.script)

    def test_sport_colours_can_be_seen_on_every_pane(self) -> None:
        for theme, t in (("dark", self.dark), ("light", self.light)):
            panes = {where: bg for where, bg in self._backgrounds(t).items() if not where.startswith("field")}
            for name in ("--solid", "--solid2", "--glass-solid"):
                panes[name] = _rgb(t[name])[:3]
            for sport in self.SPORTS:
                line = _rgb(t[f"--{sport}-line"])[:3]
                for where, bg in panes.items():
                    ratio = _contrast(line, bg)
                    # A stroke or icon needs 3:1 (WCAG 1.4.11).
                    self.assertGreaterEqual(ratio, 3.0, f"{theme} {sport} line on {where}: {ratio:.2f}")
                # Text set on a filled block uses --sport-ink.
                ratio = _contrast(_rgb(t["--sport-ink"])[:3], _rgb(t[f"--{sport}"])[:3])
                self.assertGreaterEqual(ratio, 4.5, f"{theme} ink on {sport} fill: {ratio:.2f}")

    def test_done_is_filled_planned_is_outlined_missed_is_dashed_grey(self) -> None:
        self.assertIn('function stateCls(state){ return state==="done"?"st-done":state==="missed"?"st-missed":"st-planned"; }',
                      self.script)
        for selector in (".sblock", ".cg-ev.wo", ".mc-wo"):
            done = re.search(re.escape(selector) + r"\.st-done\{([^}]*)\}", self.style)
            missed = re.search(re.escape(selector) + r"\.st-missed\{([^}]*)\}", self.style)
            self.assertIsNotNone(done, selector)
            self.assertIsNotNone(missed, selector)
            self.assertIn("background:var(--sport,", done.group(1), selector)
            self.assertIn("color:var(--sport-ink)", done.group(1), selector)
            self.assertIn("dashed var(--missed)", missed.group(1), selector)
        for selector in (".sdot", ".sring", ".spill", ".ag-wo"):
            self.assertRegex(self.style, re.escape(selector) + r"\.st-missed(::before)?\{[^}]*dashed var\(--missed\)")
        # Missed is grey, in both themes. Nothing in the palette is red.
        self.assertEqual(self.dark["--missed"], "var(--g3)")
        for theme, t in (("dark", self.dark), ("light", self.light)):
            r, g, b, _ = _rgb(self._value(t, "--missed"))
            self.assertGreaterEqual(b, r, theme)
            for name, value in t.items():
                if not re.fullmatch(r"#[0-9A-Fa-f]{3,6}", value):
                    continue
                rr, gg, bb, _ = _rgb(value)
                hue, sat, _v = colorsys.rgb_to_hsv(rr / 255, gg / 255, bb / 255)
                self.assertFalse(sat > 0.35 and (hue < 0.04 or hue > 0.95), f"{theme} {name} {value} is red")

    def test_the_calendar_shows_sport_and_state_on_every_block(self) -> None:
        for block in ('class="cg-ev wo ${calCls(', 'class="cg-ev wo strength-session ${calCls(',
                      'class="cg-ev wo secondary-session ${calCls(', 'class="mc-wo ${calCls(',
                      'class="mc-wo mc-strength ${calCls(', 'class="mc-wo mc-secondary ${calCls(',
                      'class="ag-wo ${calCls(', 'class="ag-wo ag-strength ${calCls(',
                      'class="ag-wo ag-secondary ${calCls('):
            self.assertIn(block, self.script)
        self.assertIn('function calCls(sport,key){ return sportCls(sport)+" "+stateCls(_calState[key]); }', self.script)
        # The state is also said in words, and there is a key for the colours.
        self.assertIn('<span class="ag-state">', self.script)
        key = self.html[self.html.index('id="cal-key"'):][:700]
        for word in ("Swim", "Bike", "Run", "Lift", "Done", "Planned", "Missed"):
            self.assertIn(f">{word}</span>", key)
        # The calendar never waits for the activity list before it draws.
        self.assertNotIn("await calActivities", self.script)

    def test_rings_are_thick_round_capped_arcs_on_a_track_of_their_own_hue(self) -> None:
        self.assertIn(".ring circle{fill:none;stroke:var(--ring,var(--ink));}", self.style)
        self.assertIn(".ring .trk{stroke-opacity:.2;}", self.style)
        self.assertRegex(self.style, r"\.ring \.arc\{stroke-linecap:round;")
        self.assertIn("function ringSVG(o){", self.script)
        for rule in (".r-sleep{--ring:var(--ring-sleep);}", ".r-ready{--ring:var(--ring-ready);}",
                     ".r-strain{--ring:var(--ring-train);}"):
            self.assertIn(rule, self.style)

    # -- type and chrome ---------------------------------------------------------

    def test_type_is_the_rounded_system_face_and_nothing_is_downloaded(self) -> None:
        self.assertEqual(self.dark["--font"], 'ui-rounded,"SF Pro Rounded",-apple-system,system-ui,sans-serif')
        self.assertRegex(self.style, r"\n\s*body\{[^}]*font:15px/1\.5 var\(--font\)")
        for banned in ("@font-face", "fonts.googleapis", "fonts.gstatic", "@import"):
            self.assertNotIn(banned, self.html)

    def test_monospace_lives_only_on_the_stats_tab(self) -> None:
        style = re.sub(r"/\*.*?\*/", "", self.style, flags=re.S)
        uses = [m.start() for m in re.finditer(r"var\(--mono\)|monospace", style)]
        token = style.index("--mono:")
        self.assertGreaterEqual(len(uses), 2)
        outside = []
        for at in uses:
            if token <= at < style.index(";", token):
                continue
            rule_start = style.rindex("}", 0, at) + 1
            selector = style[rule_start:style.index("{", rule_start)].strip()
            if not all(part.strip().startswith("#main-stats") for part in selector.split(",")):
                outside.append(selector)
        self.assertEqual(outside, [])
        self.assertNotIn("monospace", self.script)
        self.assertNotIn("var(--mono)", self.script)

    def test_nothing_decorative_that_reads_as_machine_made(self) -> None:
        for banned in ("background-clip:text", "-webkit-text-fill-color", "confetti"):
            self.assertNotIn(banned, self.html)
        # No emoji anywhere in the page source.
        self.assertIsNone(re.search("[\U0001F000-\U0001FAFF\uFE0F]", self.html))
        # The reference's name and its mountain wording stay out of the app.
        visible = re.sub(r"/hill\|climb\|elevation\|mountain/", "", self.html)
        self.assertIsNone(re.search(r"summit|climb|mountain", visible, re.I))

    def test_six_tabs_in_a_glass_capsule_with_icon_over_label(self) -> None:
        views = ["dash", "coach", "calendar", "fuel", "lift", "stats"]
        labels = ["Today", "Coach", "Calendar", "Fuel", "Lifting", "Stats"]
        for start, end in (('<nav class="tabs" id="tabs">', "</nav>"), ('<nav class="botnav" id="botnav"', "</nav>")):
            nav = self.html[self.html.index(start):]
            nav = nav[:nav.index(end)]
            self.assertEqual(re.findall(r'data-view="([a-z]+)"', nav), views)
            for label in labels:
                self.assertIn(f"{label}<", nav)
        bar = self.html[self.html.index('<nav class="botnav" id="botnav"'):]
        bar = bar[:bar.index("</nav>")]
        # Icon first, then the word.
        self.assertEqual(len(re.findall(r"<button[^>]*><svg[^>]*aria-hidden=\"true\">.*?</svg>[A-Z]", bar)), 6)
        rule = re.search(r"\n\s*\.botnav\{([^}]*)\}", self.style)
        self.assertIsNotNone(rule)
        for needed in ("grid-template-columns:repeat(6,", "background:var(--glass", "backdrop-filter:var(--blur",
                       "border-radius:"):
            self.assertIn(needed, rule.group(1))
        self.assertIn('stats:"Stats"', self.script)

    # -- contrast, computed from the tokens ---------------------------------

    def _backgrounds(self, t: dict[str, str]) -> dict[str, tuple[float, float, float]]:
        out: dict[str, tuple[float, float, float]] = {}
        for end in ("--flow-lo", "--flow-hi"):
            field = _rgb(t[end])[:3]
            pane = _over(_rgb(t["--surface"]), field)
            out[f"field {end}"] = field
            out[f"pane over {end}"] = pane
            out[f"wash on pane over {end}"] = _over(_rgb(t["--surface2"]), pane)
        return out

    def test_muted_text_is_readable_on_a_pane_over_any_part_of_the_field(self) -> None:
        for theme, t in (("light", self.light), ("dark", self.dark)):
            muted = _rgb(t["--muted"])[:3]
            for where, bg in self._backgrounds(t).items():
                if where.startswith("field"):
                    continue
                ratio = _contrast(muted, bg)
                self.assertGreaterEqual(ratio, 4.5, f"{theme} muted on {where}: {ratio:.2f}")

    def test_labels_on_the_bare_field_use_a_colour_that_survives_it(self) -> None:
        for theme, t in (("light", self.light), ("dark", self.dark)):
            for name in ("--ink", "--ink2"):
                ink = _rgb(t[name])[:3]
                for end in ("--flow-lo", "--flow-hi"):
                    ratio = _contrast(ink, _rgb(t[end])[:3])
                    self.assertGreaterEqual(ratio, 4.5, f"{theme} {name} on {end}: {ratio:.2f}")

    def test_views_with_text_on_the_bare_field_do_not_use_the_quiet_grey(self) -> None:
        self.assertIn("#main-calendar{--muted:var(--ink2);}", self.style)
        self.assertRegex(self.style, r"\.coach-empty\{[^}]*color:var\(--ink2\)")
        self.assertRegex(self.style, r"\.coach-thinking-status\{color:var\(--ink2\)")

    def test_solid_panes_keep_muted_text_readable(self) -> None:
        for theme, t in (("light", self.light), ("dark", self.dark)):
            muted = _rgb(t["--muted"])[:3]
            for name in ("--solid", "--solid2", "--solid3", "--glass-solid"):
                ratio = _contrast(muted, _rgb(t[name])[:3])
                self.assertGreaterEqual(ratio, 4.5, f"{theme} muted on {name}: {ratio:.2f}")


if __name__ == "__main__":
    unittest.main()
