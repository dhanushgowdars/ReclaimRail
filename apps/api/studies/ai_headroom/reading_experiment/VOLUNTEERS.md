# The volunteer kit: for the project owner

Everything that the volunteers need stands inside their Excel file: the first sheet explains, the second one has yellow
columns with lists to choose from. They need no program from us and no technical knowledge. **All stories are invented.**

## Who is needed

| Part | People | Time for each, about | What they must be able to do |
| --- | --- | --- | --- |
| Writer | **4 to 6**, one table each. A person may take two | 1 hour for a table | tables 1 and 2: English. 3 and 4: Hindi, in Hindi letters. 5 and 6: Hinglish |
| Reader | **2** | 2 hours, and 2 hours again some days later | read English, Hindi and Hinglish well |
| Third person | **1** | up to 1 hour, last | the same as a reader |
| Two people with a clock | not now | 1 hour | only after a later approval. Do not invite them yet |

The times are estimates. Everybody:

- is 18 or older, and has used UPI or a card in an online shop;
- does not work on ReclaimRail and has not seen its code, tests or earlier messages;
- has **one** part only. A writer is no reader, and the readers do not talk with each other;
- has a computer with Excel, LibreOffice or Google Sheets. A phone with the Excel app works, but it is tiring;
- uses no AI, no translator and no help of a friend. Otherwise the test is worth nothing;
- helps freely, can stop at any time and knows that an AI service may read the invented messages later.

All six tables are needed: 120 of the 132 messages must count, and at least 38 in each language.

## Messages for WhatsApp

Replace what stands in square brackets. Send each person only their own part and file, in a private chat and not in a group.

**Invitation, English**

> Hi [name]! I am building a student project that helps online shops when a payment gets stuck. I want to test whether a
> computer understands real people's messages, and I need your help 🙂
>
> You fill in one Excel file with invented stories. No technical knowledge, no app to install, no real payment or personal
> data. It takes about [1 hour / 2 x 2 hours], until [date].
>
> Good to know: please do it yourself, without ChatGPT. Your name stays with me. An AI service may later read the invented
> messages, without your name. You can stop at any time.
>
> Would you like to help? Which do you write comfortably: English, Hindi (हिन्दी), Hinglish?

**Invitation, Hinglish**

> Hi [name]! Main ek student project bana [raha/rahi] hoon jo online shops ki madad karta hai jab payment atak jaata hai.
> Mujhe test karna hai ki computer logon ke messages samajhta hai ya nahi, aur isme aapki help chahiye 🙂
>
> Bas ek Excel file bharni hai, sab kahaniyan banayi hui hain. Koi technical knowledge nahi chahiye, koi app nahi, koi
> asli payment ya personal details nahi. Time: lagbhag [1 ghanta / 2 x 2 ghante], [date] tak.
>
> Zaroori baat: please khud likhein, ChatGPT ke bina. Aapka naam sirf mere paas rahega. Baad mein ek AI service ye banaye
> hue messages padh sakti hai, aapke naam ke bina. Aap kabhi bhi ruk sakte hain.
>
> Kya aap help karenge? Aap kismein aaram se likhte hain: English, Hindi (हिन्दी), ya Hinglish?

**With the file, for a writer**

> Thank you! 🙏 Here is your file. Please open it on a computer, read the first sheet, then write in the yellow column of
> the sheet "Fill in". Use your own words. Save it and send it back here with the same file name, until [date].

**With the first file, for a reader**

> Thank you! 🙏 Please open the file, read the first sheet, then fill in the yellow columns. Please do not talk about it with
> anybody. Note how many minutes you needed in all and send me the number with the file, until [date]. A second file follows
> later.

**With the second file, for a reader or the third person**

> Here is the next file. This time you also see the payments. The first sheet explains it. Please send it back with the same
> file name, until [date]. Thank you!

**Reminder**

> Hi [name], a small reminder about the Excel file 🙂 Is [date] still possible for you? If not, no problem, just tell me.

## What you do

1. Unpack the kit to `C:\reading-experiment`. Keep this folder out of Git, out of shared folders and away from every AI.
2. Ask the people. Write their names into `people.xlsx`.
3. Send `send\writer-1.xlsx` to `writer-6.xlsx`, one to each writer. Whoever becomes a reader may try `practice-words.xlsx`
   and `practice-payments.xlsx` first. Practice never counts.
4. Put each file that comes back into `returned`, **with the same name**. WhatsApp sometimes adds "(1)": remove it. Look only whether the
   yellow column is filled. Do not correct anything.

When all six are back, open PowerShell in `apps\api` of the repository, with the branch that holds this experiment:

```powershell
uv run python -m studies.ai_headroom.reading_experiment messages C:\reading-experiment
```

It checks the files, says in which row something is missing, and puts `reader-1-words.xlsx` and `reader-2-words.xlsx` into
`send`. Before you run it, all yellow columns of `people.xlsx` must be filled for the writers and both readers.

5. Send those two. When both are back, write the minutes into `people.xlsx`, then:

```powershell
uv run python -m studies.ai_headroom.reading_experiment payments C:\reading-experiment
```

6. Send `reader-1-payments.xlsx` and `reader-2-payments.xlsx`. When both are back:

```powershell
uv run python -m studies.ai_headroom.reading_experiment decisions C:\reading-experiment
```

7. If `third.xlsx` appears in `send`, send it to the third person. When it is back, run the last command again.
8. Then tell Session B that the set is complete. Send **no file and no message**, only that it is done. The seal comes next.

If a command ends with an error, nothing is lost. Ask the person about the row that it names, or ask Session B with the
error text. It never holds a message or a name.
