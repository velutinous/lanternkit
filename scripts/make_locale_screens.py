"""Draw the made-up screens that ship with LocaleWitness. Needs the DejaVu Sans font and Pillow with Raqm for Arabic."""
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
HOME = Path(__file__).parent.parent / "src" / "lanternkit" / "assets" / "localewitness"
WIDE, HIGH = 390, 600
RTL = {"ar", "he"}


def draw(words: dict, code: str, faults=(), shift=0, palette=((28, 74, 140), (236, 240, 247))) -> Image.Image:
    """One settings screen. Everything is placed for left-to-right, then mirrored for Arabic and Hebrew."""
    page = Image.new("RGB", (WIDE, HIGH), (255, 255, 255))
    pen, flip = ImageDraw.Draw(page), code in RTL
    say = lambda key: words[key].replace("{name}", "Mia").replace("{count}", "3")
    strong, soft = palette

    def box(a, b, c, d, fill, radius=8, keep=False):
        if flip and not keep:
            a, c = WIDE - c, WIDE - a
        pen.rounded_rectangle((a, b, c, d), radius, fill=fill)
        return a, c

    def text(x, y, value, size, fill, limit=None):
        font = ImageFont.truetype(FONT, size)
        way = {"direction": "rtl", "language": code} if flip else {}
        patch = Image.new("RGBA", (WIDE * 2, size * 2), (0, 0, 0, 0))
        ImageDraw.Draw(patch).text((WIDE * 2 - 2 if flip else 2, size), value, font=font, fill=fill, anchor="rm" if flip else "lm", **way)
        if limit:  # what a fixed-width box does to text that's too long
            patch = patch.crop((WIDE * 2 - limit, 0, WIDE * 2, size * 2) if flip else (0, 0, limit, size * 2))
        page.paste(patch, (WIDE - x - patch.width if flip else x, y - size), patch)

    box(0, 0, WIDE, 64, strong, 0)
    points = [(34, 20), (22, 32), (34, 44)]
    if flip and "arrow" not in faults:
        points = [(WIDE - x, y) for x, y in points]
    elif flip:
        points = [(WIDE - 56 + x, y) for x, y in points]  # in the right place, but still pointing left
    pen.line(points, fill="white", width=4, joint="curve")
    text(56, 32, say("title"), 20, "white")
    text(24, 100 + shift, say("hello"), 20, (30, 34, 44))
    text(24, 136 + shift, say("news"), 15, (80, 86, 100))
    for n, key in enumerate(("sound", "night", "backup")):
        y = 170 + shift + n * 70
        box(16, y, WIDE - 16, y + 56, soft)
        text(32, y + 28, say(key), 17, (30, 34, 44))
        stuck = flip and f"toggle{n}" in faults
        a, _ = box(310, y + 14, 358, y + 42, strong if n % 2 == 0 else (150, 156, 170), 14, keep=stuck)
        on = n % 2 == 0
        pen.ellipse((a + (23 if on != flip else 3), y + 17, a + (45 if on != flip else 25), y + 39), fill="white")
    y = 400 + shift
    box(16, y, 186, y + 48, strong)
    text(32, y + 24, say("save"), 16, "white", limit=138 if "roomy" not in faults else None)
    text(210, y + 24, say("cancel"), 16, strong)
    text(24, 500 + shift, say("help"), 15, (80, 86, 100))
    return page


EN = {"title": "Settings", "hello": "Hello, {name}!", "news": "You have {count} new messages", "sound": "Sound", "night": "Night mode", "backup": "Back up now", "save": "Save changes", "cancel": "Cancel", "help": "Need help? Ask us."}
DE = {"title": "Einstellungen", "hello": "Hallo!", "news": "Du hast {count} neue Nachrichten", "sound": "Ton", "night": "Nachtmodus", "backup": "Jetzt sichern", "save": "Änderungen speichern", "cancel": "Abbrechen", "help": "Brauchst du Hilfe? Frag uns."}
AR = {"title": "الإعدادات", "hello": "مرحبا، {name}!", "news": "لديك {count} رسائل جديدة", "sound": "الصوت", "night": "الوضع الليلي", "backup": "نسخ احتياطي الآن", "save": "حفظ", "cancel": "إلغاء", "help": "هل تحتاج إلى مساعدة؟"}
FR = {"title": "Réglages", "hello": "Bonjour, {name} !", "news": "Vous avez {count} nouveaux messages", "sound": "Son", "night": "Mode nuit", "backup": "Sauvegarder", "save": "Enregistrer", "cancel": "Annuler", "help": "Besoin d'aide ? Demandez-nous."}
ES = {"title": "Ajustes", "hello": "Hola, {name}.", "news": "Tienes {count} mensajes nuevos", "sound": "Sonido", "night": "Modo noche", "backup": "Copia ahora", "save": "Guardar", "cancel": "Cancelar", "help": "Ayuda"}
HE = {"title": "הגדרות", "hello": "שלום, {name}!", "news": "יש לך {count} הודעות חדשות", "sound": "צליל", "night": "מצב לילה", "backup": "גיבוי עכשיו", "save": "שמירה", "cancel": "ביטול", "help": "צריך עזרה?"}
NL = {"title": "Instellingen", "hello": "Hallo, {name}!", "news": "Je hebt {count} nieuwe berichten", "sound": "Geluid", "night": "Nachtstand", "backup": "Nu opslaan", "save": "Wijzigingen bewaren", "cancel": "Annuleren", "help": "Hulp nodig? Vraag het ons."}


def put(folder: str, code: str, words: dict, faults=(), **how) -> None:
    (HOME / folder).mkdir(parents=True, exist_ok=True)
    (HOME / folder / f"{code}.json").write_text(json.dumps(words, ensure_ascii=False, indent=1) + "\n", "utf-8")
    draw(words, code, faults, **how).save(HOME / folder / f"{code}.png", optimize=True)


for folder, others in {"sample": [("de", DE, (), {}), ("ar", AR, ("toggle1",), {})], "shifted": [("fr", FR, (), {"shift": 14}), ("ar", AR, (), {"shift": 8})], "mixed": [("es", {**ES, "title": "Perfil", "hello": "Adiós", "news": "Nada", "sound": "Luz", "night": "Día", "backup": "Borrar", "save": "Abrir", "cancel": "Volver", "help": "Contacto"}, (), {})]}.items():
    put(folder, "en", EN)
    for code, words, faults, how in others:
        put(folder, code, words, faults, **how)
draw(ES, "es").save(HOME / "mixed" / "es.png")  # the words file belongs to another screen

rng, truth = random.Random(8), {}
pool = {"de": DE, "fr": FR, "es": ES, "nl": NL, "ar": AR, "he": HE}
for n in range(12):
    code = list(pool)[n % 6]
    words, faults, want = dict(pool[code]), [], []
    if code == "de":
        words["hello"] = "Hallo, {name}!"
    if code in RTL and rng.random() < 0.7:
        fault = rng.choice(["arrow", "toggle0", "toggle1", "toggle2"])
        faults.append(fault)
        want.append("direction" if fault == "arrow" else "mirror")
    if code in ("de", "nl"):
        if rng.random() < 0.5:
            want.append("clipped")
        else:
            words["save"] = "Bewaren" if code == "nl" else "Speichern"
    if rng.random() < 0.4:
        words["news"] = words["news"].replace("{count} ", "")
        want.append("placeholder")
    colour = rng.choice([((28, 74, 140), (236, 240, 247)), ((120, 40, 60), (248, 238, 240)), ((20, 100, 80), (232, 245, 240))])
    put(f"held-out/{n:02}", "en", EN, palette=colour)
    put(f"held-out/{n:02}", code, words, faults, shift=rng.randrange(0, 20), palette=colour)
    truth[f"{n:02}"] = want
(HOME / "held-out" / "truth.json").write_text(json.dumps(truth, indent=1) + "\n", "utf-8")
