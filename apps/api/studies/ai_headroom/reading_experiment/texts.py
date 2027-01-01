"""What the people read, in the first sheet of each Excel file. No technical words."""

from typing import Final

_EVERYBODY: Final = (
    "Thank you for helping! This is not a test of you. There are no trick questions.",
    "Open the second sheet, 'Fill in' (below). Fill in only the YELLOW columns. "
    "Please do not change, sort or delete anything else.",
    "Work alone. Please do not use ChatGPT or another AI, a translator or a friend's help.",
    "Everything here is invented. Never write a real name, phone number, account number, "
    "UPI ID or a real purchase.",
    "What you write is kept without your name next to it when it is tested. Later an AI service on "
    "the internet may read the invented messages, because that is what we want to test.",
    "You may take breaks, and you may stop at any time without giving a reason.",
    "When you are done: save, keep the name of the file, and send it back in the same chat.",
)
WRITER: Final = (
    *_EVERYBODY,
    "",
    "YOUR PART: be the customer. About 1 hour.",
    "Each row tells a short story. Imagine that it happened to you. In the yellow column, write "
    "the message that you would send to the shop, as you would on WhatsApp.",
    "• Use the language of the row. Hindi: in Hindi letters (हिन्दी). Hinglish: Hindi and English "
    "mixed, in English letters. English: as you normally write it.",
    "• Short, long, polite, angry, with spelling mistakes: all of it is fine.",
    "• Use your own words. Do not copy the sentences of the story.",
    "• Write each message new. Do not use the same sentence again with another amount.",
    "• Do not write the letters A, B and so on. A real customer does not know them.",
    "• If a row is not possible for you, leave it empty and tell the person who sent the file.",
)
WORDS: Final = (
    *_EVERYBODY,
    "",
    "YOUR PART: understand the customer. About 2 hours. Please write down how many minutes you "
    "needed in all, and send the number together with the file.",
    "You see messages from customers to a shop. Say only what the WORDS say. Do not guess what "
    "really happened. Do not talk about them with the other reader.",
    "• The customer says: choose from the list. If they say two or three things, use the next two "
    "columns as well. Otherwise leave those two empty.",
    "• Does the customer sound sure? 'Money was cut' is Yes. 'I think money was cut' is No.",
    "• Amount: only if the message names one. Write digits only, for example 1249.",
    "• Way of paying: only if the message names one. Google Pay, PhonePe and BHIM are UPI.",
)
_DECIDE: Final = (
    "WHICH PAYMENT? Choose the letter of the one payment that the customer is talking about.",
    "• Choose 'None, or I cannot tell' if it could be more than one, if none of them fits, or if "
    "the message is about no payment. Please do not guess.",
    "• 'I will pay' or 'I will try again': choose the payment made AFTER the message, if there is "
    "exactly one. Otherwise choose 'None, or I cannot tell'.",
    "• Money that the shop has sent back still belongs to that payment.",
    "",
    "WHAT SHOULD THE SHOP DO NEXT? Think of a careful and friendly shop. Go through this list from "
    "the top and choose the first one that fits:",
    "1. Send nothing more: the customer wants no more messages.",
    "2. A person must read and answer: somebody at the shop has to look at this.",
    "3. Wait: the customer will pay, or the bank has not decided yet. Nobody has to answer now.",
    "4. Nothing, it is paid: and the customer needs nothing.",
    "5. One friendly reminder to pay is fine: nothing speaks against it.",
)
PAYMENTS: Final = (
    *_EVERYBODY,
    "",
    "YOUR PART: decide for the shop. About 2 hours. Do not talk about it with the other reader.",
    "You see the messages again, and now also the payments that the shop sees. The shop looked "
    "later, so a payment can be newer than the message.",
    "",
    *_DECIDE,
)
THIRD: Final = (
    *_EVERYBODY,
    "",
    "YOUR PART: two people did not agree about these messages. Your answer decides. You do not see "
    "their answers, so that you can think freely.",
    "",
    *_DECIDE,
)
CLOCK: Final = (
    *_EVERYBODY,
    "",
    "YOUR PART: you work at the shop and go through these messages. About 1 hour. Use a clock that "
    "shows seconds, for example the one on your phone.",
    "• BEFORE you read a row, write the time with seconds, for example 14:05:10.",
    "• Read, decide, and choose both answers. Then write the time again.",
    "• Do one row after the other, from the top. Take a break only between two rows.",
    "• Some rows already show a suggestion. IT CAN BE WRONG. Check it.",
    "",
    *_DECIDE,
)
HELPERS: Final = (
    "This file is only for you. It holds names. Keep it on your computer and send it to nobody.",
    "Write the name of each helper in 'Fill in'. A writer may take two tables: write the same name "
    "twice. Leave the name empty where nobody helps yet.",
    "'Works on this project?': Yes only for somebody who works on ReclaimRail.",
    "Minutes: only for the two readers, for their first table.",
    "timed-1 and timed-2 are needed much later, if at all. Leave them empty for now.",
)

# For practice only. These never count and stand in no story.
PRACTICE_WORDS: Final = tuple(
    {"id": f"p-{number}", "language": language, "message": message}
    for number, (language, message) in enumerate(
        (
            ("english", "My 300 rupees went from GPay yesterday. Where is my order?"),
            ("hinglish", "Shayad paisa kat gaya hai, pakka nahi pata"),
            ("hindi", "अभी पैसे नहीं हैं, शुक्रवार को दे दूँगा"),
            ("english", "Already paid. And please do not message me again."),
            ("hinglish", "Ye shirt blue color mein bhi hai kya?"),
        ),
        start=1,
    )
)
PRACTICE_PAYMENTS: Final = (
    {
        "id": "p-1",
        "language": "english",
        "message": "My 300 rupees went from GPay yesterday. Where is my order?",
        "written": "4 January, 10:00",
        "payments": (
            "A: 300 rupees by UPI, 3 January, 18:00, not decided, the bank has not answered yet. "
            "B: 800 rupees by card, 3 January, 18:10, failed."
        ),
    },
    {
        "id": "p-2",
        "language": "hinglish",
        "message": "Shayad paisa kat gaya hai, pakka nahi pata",
        "written": "4 January, 10:00",
        "payments": (
            "A: 500 rupees by UPI, 4 January, 09:00, not decided, the bank has not answered yet. "
            "B: 500 rupees by card, 4 January, 09:10, not decided, the bank has not answered yet."
        ),
    },
    {
        "id": "p-3",
        "language": "hindi",
        "message": "अभी पैसे नहीं हैं, शुक्रवार को दे दूँगा",
        "written": "4 January, 10:00",
        "payments": "A: 450 rupees by card, 4 January, 09:00, failed.",
    },
)
