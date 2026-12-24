"""Small ordering vocabulary for mixed English, Roman Hindi and Hindi transcripts."""

import re
import unicodedata

SCRIPT = {
    "मेरा": "mera",
    "मेरे": "mere",
    "मुझे": "mujhe",
    "भाई": "bhai",
    "कुछ": "kuch",
    "तेज़": "tez",
    "तीखा": "teekha",
    "तीखी": "teekhi",
    "कम": "kam",
    "सस्ता": "sasta",
    "जल्दी": "jaldi",
    "मीठा": "meetha",
    "शाकाहारी": "shakahari",
    "वेज": "veg",
    "जैन": "jain",
    "ऑर्डर": "order",
    "आर्डर": "order",
    "करो": "karo",
    "कर": "kar",
    "दिखाओ": "dikhao",
    "लाओ": "lao",
    "पहला": "pehla",
    "पहले": "pehle",
    "दूसरा": "dusra",
    "तीसरा": "teesra",
    "वाला": "wala",
    "एक": "ek",
    "दो": "do",
    "तीन": "teen",
    "चार": "chaar",
    "पांच": "paanch",
    "पाँच": "paanch",
    "सौ": "sau",
    "हज़ार": "hazaar",
    "हजार": "hazaar",
    "रुपये": "rupaye",
    "रुपए": "rupaye",
    "मिनट": "minute",
    "के": "ke",
    "से": "se",
    "में": "mein",
    "अंदर": "andar",
    "तक": "tak",
    "बिना": "bina",
    "नहीं": "nahi",
    "नही": "nahi",
    "मत": "mat",
    "देना": "dena",
    "डालना": "daalna",
    "हाँ": "haan",
    "हां": "haan",
    "न": "na",
    "ना": "na",
    "कहाँ": "kahan",
    "है": "hai",
    "मूंगफली": "moongphali",
    "दूध": "doodh",
    "अंडा": "anda",
    "बादाम": "badam",
    "एलर्जी": "allergy",
    "डोसा": "dosa",
    "दोसा": "dosa",
    "मसाला": "masala",
    "चिकन": "chicken",
    "बिरयानी": "biryani",
    "पनीर": "paneer",
    "वही": "wahi",
    "फिर": "phir",
    "कार्ट": "cart",
    "और": "aur",
    "या": "or",
    "ग्लूटेन": "gluten",
    "सोया": "soy",
    "काजू": "kaju",
    "तीस": "tees",
    "बीस": "bees",
    "चाहिए": "chahiye",
    "प्लेट": "plate",
    "बिल": "bill",
    "एड": "add",
    "ऐड": "add",
    "डालो": "daalna",
    "हटाओ": "hatao",
    "इसको": "isko",
    "रोज": "roz",
    "पिछला": "pichla",
    "मंगवा": "mangwa",
    "कैंसिल": "cancel",
    "किधर": "kidhar",
    "हांजी": "haan",
    "दिखा": "dikha",
    "रद्द": "cancel",
    "करना": "karna",
}
HINDI = re.compile(
    r"[\u0900-\u097f]|\b(?:bhai|mujhe|mera|meri|mere|kuch|dikhao|chahiye|lao|khilao|mangwa|dena|mat|nahi|nahin|haan|karo|karna|bina|wala|waala|wahi|andar|sasta|jaldi|meetha|teekh\w*|tikha|shakahari|kitna|kahan|kidhar|pichla|rupaye|rupay|moongphali|namaste|batao|kya|aaj|lagao|hatao|banao|mild karo)\b"
)
NUM = {
    "ek": 1,
    "do": 2,
    "teen": 3,
    "chaar": 4,
    "char": 4,
    "paanch": 5,
    "panch": 5,
    "chhe": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
    "bees": 20,
    "tees": 30,
    "chaalis": 40,
    "pachaas": 50,
}
AMOUNT = "|".join(NUM)
COMMANDS = {
    "my usual": r"(?:(?:mera|meri|mere|mujhe) )?(?:usual|pichla order|wahi|pehle wala|roz wala)(?: (?:dikhao|batao|kya hai|chahiye))?",
    "add my usual": r"(?:mera |mujhe )?(?:usual|wahi|pichla order|roz wala) (?:phir se )?(?:order |add )?(?:kar do|karo|lao|mangwa do)",
    "track order": r"(?:(?:mera|mere) )?order (?:kahan hai|kidhar hai|track karo|ka status(?: batao)?|kab aayega)",
    "cancel order": r"(?:mera )?order (?:cancel|radd) (?:kar do|karo)",
    "review order": r"(?:mera )?(?:bill|order|cart) (?:review karo|ka total dikhao|confirm karna hai)|bill dikhao|checkout karo",
    "show cart": r"(?:mera )?cart (?:dikhao|dikha do|mein kya hai)",
    "make it less spicy": r"(?:isko |thoda )?kam (?:teekha|tikha|spicy)(?: kar do| karo)?",
    "remove it": r"(?:isko |yeh |ye )?(?:cart se )?(?:hata do|hatao|nikal do)",
    "something nice": r"(?:bhai )?(?:mujhe )?(?:kuch (?:accha|achha|badiya|bhi)|bhookh lagi hai)(?: dikhao| khilao)?",
}


def confirms(message):
    # Check the whole reply before removing filler words or translating phrases.
    return message.casefold().strip(" \n\t.!।") in {
        "yes",
        "yes please",
        "confirm",
        "confirm order",
        "haan",
        "haan ji",
        "han ji",
        "ji haan",
        "haan confirm karo",
        "हाँ",
        "हां",
    }


def normalize(message):
    text = unicodedata.normalize("NFKC", message).casefold().strip(" \n\t.!?।")
    text = re.sub(r"\s+", " ", text)
    mixed = bool(
        HINDI.search(text) or re.search(r"\b(?:aur|hai|mein|se kam|ke andar)\b", text)
    )
    text = re.sub(r"[\u0900-\u0965]+", lambda m: SCRIPT.get(m[0], m[0]), text)
    text = re.sub(r"[०-९]", lambda m: str(unicodedata.digit(m[0])), text)
    hundreds = "zero one two three four five six seven eight nine".split()
    text = re.sub(
        r"\b(one|two|three|four|five|six|seven|eight|nine) hundred\b",
        lambda m: str(100 * hundreds.index(m[1])),
        text,
    )
    text = re.sub(
        r"\b(twenty|thirty|forty|fifty|sixty) (?=minutes?\b)",
        lambda m: (
            str(
                {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}[
                    m[1]
                ]
            )
            + " "
        ),
        text,
    )
    if text in {"haan", "haan ji", "han ji", "ji haan", "haan confirm karo"}:
        return "yes", True
    if text in {"nahi", "nahi ji", "nahin", "mat karo", "rehne do", "na"}:
        return "no", True
    text = re.sub(r"^(?:bhai|yaar)[, ]+", "", text)
    for command, expr in COMMANDS.items():
        if re.fullmatch(expr, text):
            return command, mixed
    if match := re.fullmatch(
        r"(?:isko |quantity |yeh )?("
        + AMOUNT
        + r"|\d{1,3})(?: plate)? (?:kar do|karo|bana do|chahiye)",
        text,
    ):
        return "make it " + str(NUM.get(match[1], match[1])), True
    if match := re.fullmatch(
        r"(pehla|pahla|dusra|doosra|teesra|chautha|paanchwa) (?:wala|waala)(?: (?:add |order )?(?:kar do|karo|chahiye|lo|dena))?",
        text,
    ):
        n = {
            "pehla": 1,
            "pahla": 1,
            "dusra": 2,
            "doosra": 2,
            "teesra": 3,
            "chautha": 4,
            "paanchwa": 5,
        }
        return f"add {n[match[1]]}", True
    text = re.sub(
        rf"\b({AMOUNT}) (sau|hazaar)\b",
        lambda m: str(NUM[m[1]] * (100 if m[2] == "sau" else 1000)),
        text,
    )
    text = re.sub(
        rf"\b({AMOUNT})(?= (?:min|rup|plate|dosa|biryani))",
        lambda m: str(NUM[m[1]]),
        text,
    )
    text = re.sub(r"\b(?:rupay[ae]?|rupaiye|rupye|rupays?)\b", "rupees", text)
    text = re.sub(
        r"₹?\s*(\d+)\s*(?:rupees|rs\.?)?\s*(ke andar|se kam|tak)\b",
        lambda m: (" under " if m[2] == "se kam" else " within ") + m[1],
        text,
    )
    text = re.sub(r"\b(?:moongfali|mungfali|moongphali|mungphali)\b", "peanut", text)
    for pattern, term in [
        (r"doodh|dudh", "milk"),
        (r"anda|ande", "egg"),
        (r"badam|kaju", "tree nut"),
        (r"meetha|mithai", "dessert"),
        (r"shakahari", "vegetarian"),
        (r"teekha|teekhi|tikha|teekhe", "spicy"),
    ]:
        text = re.sub(rf"\b(?:{pattern})\b", term, text)
    text = re.sub(r"\bkam spicy\b", "less spicy", text)
    text = re.sub(r"\b(?:mirchi|mirch) (?:kam|thodi)\b", "less spicy", text)
    text = re.sub(r"\b(?:non[- ]?veg|meat) (?:nahi|nahin|mat)\b", "vegetarian", text)
    text = re.sub(r"\b(?:bina|bagair)\b", "without", text)
    text = re.sub(r"\baur\b", "and", text)
    text = re.sub(
        r"\b(?:nahi|nahin|mat) (?:dena|daalna|dalna|chahiye|ho)\b", "nahi", text
    )
    text = re.sub(r"\bse allergy (?:hai|he)\b", "allergy", text)
    if re.search(r"\b(?:mat|nahi|nahin) (?:kar|karo|order|add|cancel|mangwa)\b", text):
        return "do not order", mixed
    if re.search(
        r"\b(?:mangwa do|order kar do|order karo|khilao|cart mein daal do|add karo|add kar do)\b",
        text,
    ):
        text = "order " + re.sub(
            r"\b(?:mangwa do|order kar do|order karo|khilao|cart mein daal do|add karo|add kar do)\b",
            "",
            text,
        )
    text = re.sub(r"\b(?:mujhe|bhai|please mujhe|plate|plates)\b", " ", text)
    return " ".join(text.split()).strip(" ,"), mixed
