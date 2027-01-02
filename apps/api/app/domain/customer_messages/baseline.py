"""Read a customer message with written rules: English, Hindi and Hinglish, no model.

This is the reader that always works, so an explicit "stop" never waits for an AI provider. It
is also the bar a model has to beat. It reports only what a rule covers. Every other sentence
makes the reading incomplete, and a person reads the message.
"""

import re
from collections.abc import Iterator, Sequence
from typing import Final

from app.domain.customer_messages.claims import (
    Certainty,
    ClaimKind,
    CustomerClaim,
    MessageReading,
    ReadingOutcome,
    ReadingRequest,
    amounts_in,
    references_in,
)

# \b does not work inside Devanagari words, because vowel signs are not letters in Python.
_LETTER: Final = r"\w\u0900-\u097F"
# Without the two Hindi full stops, which stand in the middle of that range.
LETTER: Final = re.compile(r"[\w\u0900-\u0963\u0966-\u097F]")


def _rule(*alternatives: str) -> re.Pattern[str]:
    body = "|".join(alternatives)
    return re.compile(rf"(?<![{_LETTER}])(?:{body})(?![{_LETTER}])", re.IGNORECASE)


_GAP: Final = rf"(?:\s+[{_LETTER}']+){{0,3}}?\s+"
_MESSAGE: Final = (
    r"(?:messages?|msgs?|messaging|texts?|texting|sms|e?mails?|e-?mailing|calls?|calling|"
    r"contact(?:ing)?|reminders?|reminding|notifications?|whatsapp|links?|updates?|मैसेज|"
    r"मेसेज|संदेश|कॉल|फोन|फ़ोन|संपर्क|सम्पर्क|एसएमएस|लिंक)"
)
_NO_HI: Final = r"(?:mat|na|naa|nahi+n?|nhi+|nai|मत|ना|न|नहीं|नही)"
_DO_HI: Final = (
    r"(?:kar(?:o|na|iye|en|ein|iyega|ega|e|do)?|kijiye|kijiyega|bhej(?:o|na|iye|en|ein|e|iyega|do)?|"
    r"dijiye|do|dena|करो|करना|करें|करिए|कीजिए|कीजिये|भेजो|भेजना|भेजें|भेजिए|भेजिये|दो)"
)
_MONEY_HI: Final = (
    r"(?:pais[ae]y?|paise|paisa|rup(?:aye|ay|ye|iye)|amount|money|पैसे|पैसा|रुपये|रुपए|रकम)"
)
_PAY: Final = r"(?:payments?|pay|pmt|paymnt|transactions?|txn|upi|भुगतान|पेमेंट|पेमेन्ट|ट्रांजैक्शन)"
_DONE_HI: Final = (
    r"(?:ho\s+(?:gaya|gya|gai|gayi|gyi|chuka|chuki)|hogaya|hogya|hogai|hogayi|kar\s+(?:diya|dia|di|chuka|"
    r"chuki)|kardiya|kardia|kardi|de\s+(?:diya|diye|dia|di)|bhej\s+(?:diya|diye|di)|हो\s+(?:गया|गई|गयी|चुका|"
    r"चुकी)|कर\s+(?:दिया|दी|चुका|चुकी)|दे\s+(?:दिया|दिए|दिये)|भेज\s+(?:दिया|दिए|दिये))"
)
_CUT_HI: Final = (
    r"(?:kat|kut|cut|katt|deduct|debit|कट|डेबिट)\s*(?:ho\s+)?(?:gaya|gaye|gya|gye|gai|gayi|gyi|chuke|chuka|"
    r"liya|liye|hua|hue|गया|गए|गये|गई|गयी|चुके|चुका|लिया|लिए|हुआ|हुए|हो\s+गया|हो\s+गए|हो\s+गये)"
)

# Rules that carry their own "not". They are tried first and their words are used up.
_WITH_NOT: Final[tuple[tuple[ClaimKind | None, re.Pattern[str]], ...]] = (
    # "Do not stop messaging me" is no stop, and it is no permission either.
    (
        None,
        _rule(
            r"(?:do\s+not|don't|dont|never|didn't|did\s+not|not)(?:\s+[a-z']+){0,4}?\s+(?:stop|unsubscribe)"
            r"(?:\s+(?:the\s+|these\s+)?" + _MESSAGE + r")?",
            r"(?:mat|na|nahi)\s+rok(?:o|na|iye)|(?:मत|न|नहीं)\s+रोक(?:ो|ना|िए)",
            r"no\s+(?:refund|dispute|complaint|fraud|issue|problem)s?(?:\s+needed)?",
            r"(?:do\s+not|don't|dont)\s+(?:want|need)\s+(?:a\s+|any\s+|my\s+)?refund",
            r"non[- ]?stop|bus\s+stop",
        ),
    ),
    (
        ClaimKind.STOP_CONTACT,
        _rule(
            r"(?:please\s+)?(?:do\s+not|don't|dont|never|donot)(?:\s+(?:ever|please|dare|keep|send|give|want|"
            r"any|more|me|to|further|these|your|the|receive|get|bother)){0,6}\s+(?:"
            + _MESSAGE
            + rf"|disturb|bother)(?:\s+(?:or|and)\s+{_MESSAGE})*"
            r"(?:\s+(?:me|us|again|anymore|any\s+more|please)){0,3}",
            r"(?:do\s+not|don't|dont)\s+bother\s+me",
            r"no\s+more\s+" + _MESSAGE,
            r"(?:do\s+not|don't|dont|never)\s+send\s+(?:me\s+)?(?:anything|any\s?more)",
            _MESSAGE + rf"(?:\s+(?:mujhe|muje|yaha|ab|abhi|mujhko|मुझे|अब))?\s+{_NO_HI}\s+{_DO_HI}",
            rf"(?:mujhe\s+)?{_MESSAGE}\s+(?:chahiye|chaiye)\s+{_NO_HI}|{_MESSAGE}\s+{_NO_HI}\s+(?:chahiye|"
            r"chaiye|चाहिए)",
            r"(?:pareshan|disturb|tang|परेशान|तंग)\s+(?:mat|na|nahi|मत|न|ना)\s+" + _DO_HI,
        ),
    ),
    (
        ClaimKind.MONEY_NOT_DEBITED,
        _rule(
            r"(?:money|amount|it|nothing|funds?|rupees)?\s*(?:was|is|has|have|were|did)?\s*(?:not|n't|never|"
            r"nothing)(?:\s+(?:been|get|got|was|yet)){0,2}\s+(?:debited|deducted|cut|charged)",
            r"(?:wasn't|isn't|hasn't\s+been|haven't\s+been|didn't\s+get)\s+(?:debited|deducted|cut|charged)",
            r"nothing\s+(?:was|got|has\s+been)\s+(?:debited|deducted|cut|charged)",
            r"no\s+(?:money|amount|debit|deduction)(?:\s+(?:was|has\s+been|got))?(?:\s+(?:debited|deducted|cut))?",
            rf"(?:{_MONEY_HI}\s+)?(?:nahi+n?|nhi+|nai|नहीं|नही)\s+(?:kat[ae]?|kate|kata|cut|debit|deduct|कटे|"
            r"कटा|कट|डेबिट)(?:\s+(?:hua|hue|hai|hain|gaye|gaya|हुआ|हुए|है|हैं)){0,2}",
        ),
    ),
    # "I will not pay" is a decision a person should read.
    (
        None,
        _rule(
            r"(?:will\s+not|won't|wont|not\s+going\s+to|never\s+going\s+to|refuse\s+to)\s+(?:be\s+)?pay(?:ing)?",
            rf"{_NO_HI}\s+(?:pay\s+)?(?:karunga|karungi|karenge|dunga|dungi|doonga|doongi|denge|करूंगा|करूंगी|"
            r"दूंगा|दूंगी)",
        ),
    ),
    (
        ClaimKind.PAYMENT_NOT_MADE,
        _rule(
            rf"{_PAY}(?:\s+(?:has|have|had|is|was|got|again|also|just|still|keeps|status|to|mera|meri|भी|phir))"
            r"{0,3}\s+(?:failed|failing|declined|unsuccessful|not\s+(?:successful|completed|done|going\s+"
            r"through|gone\s+through|made|working)|fail(?:\s+(?:ho\s+(?:gaya|gya|gai|gayi|raha|rahi)|hua|हो\s+"
            r"(?:गया|गई|गयी)))?|फेल(?:\s+हो\s+(?:गया|गई|गयी))?)",
            r"(?:failed|unsuccessful|declined)\s+" + _PAY,
            _PAY
            + r"\s+(?:did\s+not|didn't|does\s+not|doesn't|could\s+not|couldn't)\s+(?:go\s+through|"
            r"work|succeed|complete|happen)",
            r"(?:have\s+not|haven't|havent|had\s+not|did\s+not|didn't|didnt|not|never|could\s+not|couldn't|"
            r"unable\s+to|not\s+able\s+to|cannot|can't|cant)(?:\s+(?:yet|been|able|to|make|made|complete|"
            r"completed|do|done|the|my|a)){0,4}\s+(?:paid|pay|payment)",
            rf"(?:{_PAY}|{_MONEY_HI})\s+(?:abhi\s+(?:tak\s+)?)?{_NO_HI}\s+(?:ho|hua|hui|kiya|kia|ki|kar|diya|"
            r"diye|हुआ|हुई|हो|किया|की|कर|दिया|दिए)(?:\s+(?:hai|hain|paya|payi|pai|pa|raha|rahi|rha|rhi|saka|"
            r"saki|है|हैं|पाया|पायी|पा|रहा|रही|सका|सकी)){0,3}",
            r"unpaid",
        ),
    ),
)

_ELSEWHERE: Final = (
    r"(?:(?:by|via|with|through|using|from|in|on|at|to)\s+(?:the\s+|my\s+|a\s+|an\s+|your\s+)?(?:cash|cheque|"
    r"check|neft|rtgs|imps|bank\s+transfer|net\s?banking\s+transfer|counter|shop|store|(?:another|other|"
    r"different|second|alternate)\s+[a-z]+|someone\s+else)|(?:in\s+)?cash|(?:directly|offline|elsewhere)|"
    r"(?:doosr[aei]|dusr[aei]|alag|kisi\s+aur|दूसर[ेाी]|अलग|किसी\s+और)\s+(?:app|card|link|account|tarike|tareeke|"
    r"number|upi|bank|se|ऐप|कार्ड|लिंक|खाते|तरीके|नंबर|बैंक|से)(?:\s+(?:se|me|mein|par|से|में|पर))?|cash\s+"
    r"(?:me|mein|se)|(?:नकद|कैश)(?:\s+(?:में|से))?|dukaan\s+(?:par|pe)|दुकान\s+पर)"
)
_PAID: Final = (
    r"(?:(?:have|has|had|'ve|already|just)\s+)*(?:paid|payed)(?!\s+back)",
    r"(?:made|completed|done)\s+(?:the\s+|my\s+|a\s+)?(?:payment|transaction)",
    r"(?:payment|transaction|txn|pmt)(?:\s+(?:has|have|is|was|been|already|got|of|status)){0,4}\s+(?:done|"
    r"made|successful|success|completed|complete|gone\s+through|went\s+through|go\s+through|received|"
    r"processed|cleared)",
    rf"(?:{_PAY}|{_MONEY_HI})(?:\s+(?:maine|humne|already|pehle|toh|to|hi|bhi|मैंने|पहले|तो|ही|भी)){{0,3}}\s+"
    + _DONE_HI,
    r"(?:pay|cash)\s+(?:kiya|kia|किया)(?:\s+(?:hai|tha|है|था))?",
    r"(?:भुगतान|पेमेंट)\s+(?:किया|हुआ)(?:\s+(?:है|था))?",
)
_POSITIVE: Final[tuple[tuple[ClaimKind, re.Pattern[str]], ...]] = (
    (
        ClaimKind.STOP_CONTACT,
        _rule(
            rf"stop(?:\s+(?:all|the|these|this|those|your|payment|recovery|sending|giving|me|any|with|annoying|so\s+many)){{0,5}}\s+"
            rf"(?:{_MESSAGE}|spam(?:ming)?|bothering|disturbing|harassing|annoying|pestering)(?:\s+(?:me|us|now|"
            r"please|again)){0,2}",
            r"unsubscribe(?:\s+me)?|opt(?:ing)?[\s-]?(?:me\s+)?out",
            r"(?:remove|delete|take)\s+(?:me|my\s+(?:number|name|contact|e?mail|phone))(?:\s+(?:number|off|"
            r"from|out))?",
            r"leave\s+me\s+alone",
            r"(?:mera\s+|meraa\s+|मेरा\s+)?(?:number|नंबर)\s+(?:hata|delete|remove|nikal|हटा|निकाल)"
            r"(?:\s+(?:kar|कर))?\s+(?:do|dijiye|dena|दो|दीजिए|देना)",
            rf"{_MESSAGE}(?:\s+(?:karna|bhejna|dena|करना|भेजना|देना))?\s+(?:band|bandh|stop|बंद|बन्द)\s+{_DO_HI}",
            rf"(?:band|bandh|बंद|बन्द)\s+{_DO_HI}(?:\s+(?:ye|yeh|ये|यह))?\s+{_MESSAGE}",
        ),
    ),
    (
        ClaimKind.DISPUTE,
        _rule(
            r"refund(?:s|ed)?(?:\s+(?:my\s+money|the\s+amount|it|me))?|charge\s?back|dispute[ds]?",
            r"fraud(?:ulent)?|scam(?:med|mer)?|cheat(?:ed|ing|er)?|dhokha|dhoka|thagi|धोखा|ठगी|फ्रॉड",
            r"(?:wrong|incorrect|extra)\s+(?:amount|charge)|(?:charged|paid|debited|deducted)\s+(?:me\s+)?"
            r"(?:twice|double|two\s+times|2\s+times|extra)|(?:do\s+bar|do\s+baar|2\s+baar|दो\s+बार)",
            r"(?:did\s+not|didn't|didnt|never)\s+(?:order|buy|authori[sz]e|place|make)(?:d|ed)?(?:\s+(?:this|"
            r"it|any|an|the|that)){0,2}(?:\s+(?:order|payment|purchase|transaction))?",
            r"consumer\s+(?:court|forum)|legal\s+action|(?:file|raise|register)\s+(?:a\s+)?complaint|"
            r"shikayat|शिकायत|police",
            rf"{_MONEY_HI}\s+(?:wapas|wapis|vapas|vapis|return|back|वापस|वापिस)(?:\s+(?:karo|kar\s+do|do|"
            r"chahiye|kijiye|करो|दो|चाहिए|कीजिए))?|(?:money|amount)\s+back|रिफंड|रिफ़ंड",
        ),
    ),
    (
        ClaimKind.MONEY_DEBITED,
        _rule(
            r"(?:money|amount|it|funds?|rupees|rs|balance)?\s*(?:(?:has|have|had|was|is|were|been|got|already|"
            r"also|did|get)\s+){0,4}(?:debited|deducted|charged)(?:\s+from\s+(?:my|the)\s+[a-z]+)?",
            r"(?:money|amount|funds?)\s+(?:is|was|got|has\s+been|have\s+been|has|already|just)?\s*(?:cut|gone|"
            r"left)(?:\s+(?:from\s+)?my\s+[a-z]+)?",
            rf"(?:{_MONEY_HI}|{_PAY})?(?:\s*(?:mere|mera|account|bank|khate|se|to|toh|bhi|already|मेरे|खाते|से|"
            rf"भी|तो)){{0,4}}\s*{_CUT_HI}",
        ),
    ),
    (
        ClaimKind.PAID_ANOTHER_WAY,
        _rule(
            rf"(?:{'|'.join(_PAID)})(?:\s+(?:it|for|this|that|rs\.?|₹|inr|[\d,.]+|rupees|already|the|bill|order|"
            rf"amount|full|in|money)){{0,6}}?\s+{_ELSEWHERE}",
            rf"{_ELSEWHERE}(?:\s+(?:maine|se|me|mein|already|pay|payment|paise|paisa|मैंने|से|भुगतान|पेमेंट|"
            rf"पैसे)){{0,4}}\s+(?:{_DONE_HI}|kiya|kia|किया)",
        ),
    ),
    (
        ClaimKind.PROMISE_TO_PAY,
        _rule(
            r"(?:will|shall|i'll|we'll|going\s+to|gonna|plan\s+to|want\s+to)(?:\s+(?:definitely|surely|try\s+to|"
            r"be|make|do|complete|clear|the|this|it)){0,4}\s+(?:pay(?:ing|ment)?)(?:\s+(?:it|now|later|"
            r"tomorrow|today|tonight|soon|again|by|on|next|this|in|after|the|evening|morning|week|month|"
            r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|salary|bill|you|amount|rest)){0,5}",
            r"pay(?:ing)?\s+(?:it\s+|you\s+)?(?:tomorrow|later|tonight|soon|next\s+(?:week|month))",
            rf"(?:(?:kal|aaj|parso|shaam|sham|raat|subah|baad|abhi|jaldi|thodi|der|tak|ko|me|mein|main|कल|आज|"
            rf"परसों|शाम|रात|बाद|अभी|में|को|तक|मैं)\s+){{0,5}}(?:(?:{_PAY}|{_MONEY_HI})\s*)?(?:kar\s+|de\s+|bhej\s+|"
            r"कर\s+|दे\s+|भेज\s+)?(?:karunga|karungi|karenge|karduga|kardunga|dunga|dungi|doonga|doongi|"
            r"denge|करूंगा|करूँगा|करूंगी|करूँगी|करेंगे|दूंगा|दूँगा|दूंगी|दूँगी|देंगे)",
        ),
    ),
    (ClaimKind.PAYMENT_MADE, _rule(*_PAID)),
)

_CLAUSE_END: Final = re.compile(
    r"(?<!\brs)(?<!\d)[.](?=\s|$)|(?<=\d)[.](?=\s|$)|[!?;\n।|]+|,(?!\d)|"
    rf"(?<![{_LETTER}])(?:but|and|also|then|lekin|magar|aur|phir|isliye|so|because|however|लेकिन|मगर|और|फिर|"
    rf"इसलिए)(?![{_LETTER}])",
    re.IGNORECASE,
)
_UNSURE: Final = _rule(
    r"maybe|perhaps|probably|i\s+think|i\s+guess|might|not\s+sure|no\s+idea|don't\s+know|dont\s+know|can't\s+tell|"
    r"if|whether|when|suppose|shayad|lagta|pata\s+nahi+|agar|yadi|शायद|लगता|पता\s+नहीं|अगर|यदि",
)
_ASKS: Final = re.compile(
    r"^\W*(?:(?:hi|hello|sir|madam|please|pls)\W+)*(?:did|do|does|has|have|is|was|were|are|can|could|will|"
    r"would|should|why|how|when|what|where|kya|kyu|kyun|kab|kaise|क्या|क्यों|कब|कैसे)(?!\s+(?:not|n't))"
    rf"(?![{_LETTER}'])",
    re.IGNORECASE,
)
# "Will it end if I pay?" is no clear request to stop. A person decides.
# "Can I stop messages later?" asks about later. "Can I unsubscribe?" is a request.
_DOUBTFUL_STOP: Final = re.compile(
    r"^\W*(?:should|why|did|how|what)\b|\b(?:can|could|may)\s+i\b.*\b(?:later|in\s+future|any\s?time)\b|"
    r"\b(?:if|agar|yadi)\b|(?:अगर|यदि)\s",
    re.IGNORECASE,
)
_BARE_STOP: Final = re.compile(
    r"^\W*(?:(?:please|pls|plz|just|now|bas|ok|enough|yes|sir|bhai|kripya|कृपया|बस)\W+)*(?:stop|unsubscribe|cancel\s+"
    r"messages|band\s+karo|bas\s+karo|roko|rok\s+do|बंद\s+करो|बंद\s+करें|रोको|रुको)(?:\W+(?:stop|it|this|that|now|all|please|pls|"
    r"plz|immediately|sir|bhai|yaar|ji|here|ye|yeh|sab|ये|यह|सब))*\W*$",
    re.IGNORECASE,
)
# Words that carry no claim. A sentence made only of these needs no person.
_SMALL_TALK: Final = _rule(
    r"ok(?:ay)?|k|thanks?|thank\s+you|thx|ty|welcome|hi+|hello|hey|dear|sir|madam|ma'?am|team|bhai|bhaiya|yaar|"
    r"ji|please|pls|plz|kindly|namaste|haan|han|ha|yes|yeah|yep|sure|fine|good|great|theek|thik|hai|hain|h|"
    r"tha|hello+|dhanyavaad|dhanyawad|dhanyavad|shukriya|kripya|sorry|got\s+it|noted|alright|cool|now|again|"
    r"anymore|immediately|already|just|really|i|i'm|i've|we|me|my|mine|mera|meri|mere|maine|mene|main|mujhe|"
    r"muje|ab|abhi|kal|aaj|toh|to|bhi|hi|ye|yeh|wo|woh|se|ko|ka|ki|ke|the|a|an|it|this|that|of|for|from|on|in|"
    r"at|by|is|was|has|have|had|am|been|did|do|today|yesterday|account|bank|order|payment|amount|money|paise|"
    r"kya|can|could|you|your|yet|still|want|list|us|or|and|क्या|shop|"
    r"rs|inr|rupees|rupaye|twice|number|upi|card|gpay|phonepe|paytm|morning|evening|आज|कल|अब|अभी|जी|हाँ|हां|है|हैं|"
    r"था|थे|मैंने|मैं|मेरे|मेरा|मेरी|मुझे|ठीक|धन्यवाद|शुक्रिया|नमस्ते|कृपया|सर|भाई|से|को|का|की|के|में|तो|भी|ही|ये|यह|"
    r"खाते|पैसे|रुपये|भुगतान|पेमेंट|ऑर्डर|बैंक",
)
# "No thanks" turns something down, and nobody but the customer knows what: the payment or our
# messages. Hindi and Hinglish words for "no" are not small talk, so a person reads those anyway.
_NO: Final = _rule(r"(?:please\s+)?no(?:\s+(?:no|thank\s+you|thanks?|thx|ty|please|pls|plz))*")
# "Order no. 4821" is a number, and "no idea" is a guess.
_NO_REFUSAL: Final = _rule(
    r"(?:order|phone|mobile|contact|account|a/?c|card|bill|invoice|ref(?:erence)?|txn|transaction|upi|utr|id)"
    r"\s+no(?=\s*[.:#\[\d-]|\s*$|\s+(?:is|hai)\b)",
    r"no(?=\s*[.:#-]?\s*[\d\[])",
    _UNSURE.pattern,
)
# "No problem, I will pay tomorrow": a polite word and no refusal, if it stands alone.
_NO_BUT_POLITE: Final = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|sure|haan|theek\s+hai)\W+)?"
    r"(?:no\s+(?:problem|worries|issues?)|koi\s+(?:baat|dikkat|problem)\s+na(?:hi|hin|hee))"
    r"(?:\W+(?:at\s+all|sir|madam|ma'?am|bhai|bhaiya|yaar|ji|thanks?|thank\s+you))*\W*$",
    re.IGNORECASE,
)
# "No, I haven't paid yet": here the "no" only says again what the "not" says.
_NO_AS_AN_ANSWER: Final = re.compile(
    r"^\W*no(?:\W+(?:sir|madam|ma'?am|bhai|bhaiya|yaar|ji))*\W*$", re.IGNORECASE
)
_SAYS_NOT: Final = frozenset({ClaimKind.PAYMENT_NOT_MADE, ClaimKind.MONEY_NOT_DEBITED})
_LONGEST_QUOTE: Final = 500  # As ``CustomerClaim`` allows.
_FILLER: Final = re.compile(
    r"\[[a-z ]+\]|\b(?:pay|order|plink|rfnd)_[A-Za-z0-9]+\b|₹|[^\w\u0900-\u097F]+|\d+",
    re.IGNORECASE,
)
_HINDI_ROMAN: Final = _rule(
    r"nahi+n?|nhi+|mat|karo|karna|kar|gaya|gaye|gya|gayi|paise|paisa|kat|hai|hain|maine|mera|mere|mujhe|kal|"
    r"aur|lekin|bhai|kya|diya|diye|dunga|karunga|bhejo|band|toh|abhi|wapas|shayad"
)


def _clauses(text: str) -> Iterator[tuple[int, str, bool]]:
    """Each part of the message with its position and whether it ends as a question."""
    start = 0
    for end in _CLAUSE_END.finditer(text):
        yield start, text[start : end.start()], "?" in end.group()
        start = end.end()
    yield start, text[start:], False


def _languages(text: str) -> tuple[str, ...]:
    found = []
    if re.search(r"[\u0900-\u097F]", text):
        found.append("hi")
    if _HINDI_ROMAN.search(text):
        found.append("hi-Latn")
    words = re.findall(r"[a-z']+", text.casefold())
    if any(not _HINDI_ROMAN.fullmatch(word) for word in words):
        found.append("en")
    return tuple(found)


def _read_clause(clause: str) -> tuple[list[tuple[ClaimKind, int, int]], str]:
    """The claims of one part, and the words no rule used."""
    if stop := _BARE_STOP.match(clause):
        begin = len(clause) - len(clause.lstrip())
        return [(ClaimKind.STOP_CONTACT, begin, len(clause[: stop.end()].rstrip()))], ""
    found: list[tuple[ClaimKind, int, int]] = []
    left = clause
    for kind, rule in (*_WITH_NOT, *_POSITIVE):
        while match := rule.search(left):
            begin, end = match.span()
            quote = left[begin:end]
            begin += len(quote) - len(quote.lstrip())
            blank = " " * (end - match.start())
            if kind is None:
                # Understood to be no claim, but worth a person's look.
                left = left[: match.start()] + blank.replace(" ", "§") + left[end:]
                continue
            found.append((kind, begin, end))
            left = left[: match.start()] + blank + left[end:]
    return found, left


def _around(text: str, start: int, end: int) -> Iterator[tuple[str, bool]]:
    for offset, clause, question in _clauses(text):
        if offset < end and start < offset + len(clause):
            yield clause, question


def _tentative(clause: str, question: bool) -> bool:
    return question or _ASKS.search(clause) is not None or _UNSURE.search(clause) is not None


def sounds_unsure(text: str, start: int, end: int) -> bool:
    """Do these words stand in a question, a guess or a condition?"""
    return any(_tentative(*part) for part in _around(text, start, end))


def named_amount(text: str, start: int, end: int) -> int | None:
    """The one amount in these words, else in their part of the sentence, else in the message."""
    clauses = " ; ".join(clause for clause, _ in _around(text, start, end))
    for words in (text[start:end], clauses, text):
        if len(found := amounts_in(words)) == 1:
            return found[0]
    return None


def _turned_down(left: str, found: Sequence[ClaimKind], follows: str) -> re.Match[str] | None:
    """A "no" that nothing in this part, or in the part that follows, explains."""
    match = _NO.search(_NO_REFUSAL.sub(lambda words: " " * len(words.group()), left))
    if match is None:
        return None
    if not left[: match.start()].strip() and match.group().casefold() == "no":
        said = [kind for kind, _, _ in _read_clause(follows)[0]]
        if _SAYS_NOT & set(found or (said if _NO_AS_AN_ANSWER.match(left) else ())):
            return None
    return match


def _not_understood(left: str) -> bool:
    return (
        bool(_FILLER.sub(" ", _SMALL_TALK.sub(" ", _UNSURE.sub(" ", left))).strip()) or "§" in left
    )


def read_by_rules(text: str) -> MessageReading:
    amounts, references = amounts_in(text), references_in(text)
    claims: list[CustomerClaim] = []
    refusals: list[CustomerClaim] = []
    complete = True
    parts = list(_clauses(text))
    for number, (offset, clause, question) in enumerate(parts):
        if _NO_BUT_POLITE.match(clause):
            continue
        found, left = _read_clause(clause)
        certainty = Certainty.UNSURE if _tentative(clause, question) else Certainty.STATED
        for kind, begin, end in found:
            local = amounts_in(clause)
            about_money = kind is not ClaimKind.STOP_CONTACT
            claims.append(
                CustomerClaim(
                    kind=kind,
                    # "Can you please stop messaging me?" is a request, not a question.
                    certainty=(
                        Certainty.STATED
                        if kind is ClaimKind.STOP_CONTACT and not _DOUBTFUL_STOP.search(clause)
                        else certainty
                    ),
                    quote=text[offset + begin : offset + end][:_LONGEST_QUOTE],
                    start=offset + begin,
                    amount_minor=(
                        local[0]
                        if about_money and len(local) == 1
                        else amounts[0]
                        if about_money and len(amounts) == 1
                        else None
                    ),
                    payment_reference=(
                        references[0] if about_money and len(references) == 1 else None
                    ),
                )
            )
        follows = parts[number + 1][1] if number + 1 < len(parts) else ""
        refusal = _turned_down(left, [kind for kind, _, _ in found], follows)
        left = _NO.sub(" ", _UNSURE.sub(" ", left))
        if _not_understood(left):
            complete = False
        elif refusal is not None:
            # Perhaps a stop. Contact waits, and a person decides.
            refusals.append(
                CustomerClaim(
                    kind=ClaimKind.STOP_CONTACT,
                    certainty=Certainty.UNSURE,
                    # Words that a rule used are blanks in ``left``, so the text itself is quoted.
                    quote=text[offset + refusal.start() : offset + refusal.end()][:_LONGEST_QUOTE],
                    start=offset + refusal.start(),
                )
            )
    if not any(
        claim.kind is ClaimKind.STOP_CONTACT and claim.certainty is Certainty.STATED
        for claim in claims
    ):
        # In "No, please stop" the stop says it all.
        claims += refusals
    # A stop at the end of a very long message is never the one left out.
    claims.sort(key=lambda claim: (claim.kind is not ClaimKind.STOP_CONTACT, claim.start))
    if len(claims) > 20:
        # Something is left out, so this is not the whole message. A person reads it.
        complete = False
    claims = sorted(claims[:20], key=lambda claim: claim.start)
    if not claims and not complete:
        return MessageReading(
            outcome=ReadingOutcome.ABSTAINED,
            languages=_languages(text),
            complete=False,
            reason="no_rule_covers_this_message",
        )
    return MessageReading(
        outcome=ReadingOutcome.READ,
        claims=tuple(claims),
        languages=_languages(text),
        complete=complete,
    )


class RuleReader:
    """The rules behind the common interface, so every reader is compared the same way."""

    name = "rules"
    version = "rules-v2"

    async def read(self, request: ReadingRequest) -> MessageReading:
        return read_by_rules(request.text)
