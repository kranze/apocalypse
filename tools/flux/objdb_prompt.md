# Prompt-Vorlage Objekt-DB-Sprites (FLUX.2 klein 4B, Variante D)

Gewaehlt in Phase 1 (`docs/FLUX_OBJDB_TUNING.md`). Umgesetzt in `tools/flux/objdb_gen.py` (`prompt_for(obj, "D")`).
Reines Text-zu-Bild, 4 Schritte, guidance 1.0, NF4, fester Seed (Standard 7), Bildformat aus `size_m.w x size_m.d`.

## Aufbau

    Game sprite of {id mit Leerzeichen} ({name_de}), {Elterntyp-Hinweis}, made of {bis 3 Materialien};
    real size {w} m x {d} m seen from above, footprint is {nearly square | a rectangle about N times as long as wide},
    {long side vertical|horizontal}; front side at the bottom edge of the image.
    [nur bei runden Objekten:] The footprint is a perfect circle seen from above (round lid or top).
    <STYLE_D>

## STYLE_D (Kernzeilen)

- `exact top-down view straight down from the ceiling, flat orthographic plan view, only the top surface is visible (no front, no side, no perspective, no 3D, no legs or wheels seen from the side)`
- `Clean hand-drawn game illustration with crisp dark outlines, flat colours with subtle shading, no pixel art, no photorealism, muted natural colours (grey, brown, beige, olive), lightly weathered but NOT stained or dirty`
- `The whole canvas around the object is ONE perfectly uniform flat solid pure magenta #FF00FF fill like a chroma-key screen: no floor, no ground, no gradient, no vignette, no shadow, no reflection, no glow, no halo`
- `The object must not contain any magenta or pink colour, not even small accents`
- `Exactly one object, centred, filling about 80 percent of the canvas, empty background margin on all sides, nothing cropped, no text, no labels, no extra props`

## Format
Langseite 768 px (nicht 1024: Quadrat 1024x1024 spillt im 8-GB-VRAM, 54 s statt 11 s), Seitenverhaeltnis =
(w + 0.25*max(w,d)) : (d + 0.25*max(w,d)), auf 1:3.5 begrenzt, Vielfache von 16.

## Retry-Regeln (Phase 2)
1. Neuer Seed bei: Seitenverhaeltnis-Abweichung > 35 %, Objekt beruehrt Rand, Fremdobjekte.
2. Hintergrund wechseln (Variante E, `pure chroma green #00FF00`, `green` statt `magenta or pink`), wenn das Objekt
   Magenta/Rosa-Akzente hat (Rasenmaeher, Fussballtor); artpipe keyt per `--key auto` jede Randfarbe.
3. Vor artpipe immer `clean_border()` anwenden (FLUX setzt Fremdpixel in Bildecken, artpipe trimmt sonst nicht).
4. `ROUND_HINTS` in `objdb_gen.py` ist eine Namensheuristik (die DB hat kein Formfeld); Rundes ohne Treffer wird eckig.
