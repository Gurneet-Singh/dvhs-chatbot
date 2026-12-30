# DVHS AI Assistant

A chatbot that answers questions about Dougherty Valley High School: bell
schedules, events, clubs, policies, athletics and more. Its answers come from the
school's own website, documents and calendar, not from what the AI already knows.

This is a student project. It isn't an official school website.

## How it works

1. `collect.py` reads the school's website and linked documents into a
   [Chroma](https://www.trychroma.com/) database on your computer.
2. When you ask a question, an OpenAI model decides what to look up: the
   database, the bell schedules, the live school calendar, or the school's
   website.
3. The model writes an answer from those results. The app checks its links and
   weekdays before showing the final version.

It's built with Python, Flask, Chroma, the OpenAI API, and plain HTML, CSS and
JavaScript.

## Set it up

You need [Python](https://www.python.org/downloads/) 3.10 to 3.14 and an
[OpenAI API key](https://platform.openai.com/api-keys) with billing turned on.
The API is paid for separately from a ChatGPT subscription.

**1. Download the project.** Click **Code > Download ZIP** on GitHub and unzip it,
or clone it with Git. Open a terminal in the project folder.

**2. Install the packages.**

Windows:

    py -m venv .venv
    .venv\Scripts\activate
    python -m pip install -r requirements.txt

Mac or Linux:

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt

**3. Add your API key.** In a code editor, create a file named `.env` in the
project folder, next to `app.py`, with this line:

    OPENAI_API_KEY=your-key-here

Everyone who runs the project uses their own key. Git ignores `.env`, so it stays
on your computer. Never put a key in any other file.

**4. Collect the school's information.** This is free and takes several minutes.

    python collect.py

**5. Start the chatbot,** then open http://127.0.0.1:5001

    python app.py

Next time, open a terminal in the folder, run the `activate` line from step 2,
and start it with `python app.py`. Press Ctrl+C to stop it.

## If something goes wrong

- **`No module named ...`**: the packages aren't installed in the environment
  you're using. Run the last two lines of step 2 again.
- **`running scripts is disabled on this system`** (Windows PowerShell): use the
  Command Prompt instead, or skip the `activate` line and write
  `.venv\Scripts\python` in place of `python`.
- **`No OpenAI API key found`**: check that the file is named exactly `.env`, not
  `.env.txt`, and that it's next to `app.py`.
- **Port 5001 is already in use**: close the other copy, or change `PORT` in
  `app.py`.

## Changing it

- **Model:** add a line such as `OPENAI_MODEL=gpt-5.4-mini` (the default) to `.env`.
- **Behavior and tone:** edit `instructions.txt`.
- **Fresh information:** stop the chatbot and run `python collect.py` again. The
  school calendar updates by itself.
- **See what the bot finds:** run `python database.py "dress code"`, or open the
  files in `school_data/text`.

| File | What it does |
| --- | --- |
| `app.py` | Web server |
| `chatbot.py` | Talks to OpenAI and runs the searches it asks for |
| `instructions.txt` | Instructions for the model |
| `formatting.py` | Checks links and weekdays in the answers |
| `database.py` | Saves and searches the school's information |
| `events.py` | Reads the school's live calendar |
| `schedules.py` | Reads the bell schedule and district calendar PDFs |
| `collect.py` | Finds the school's pages and files and saves them |
| `readers.py` | Turns web pages, Google Docs and PDFs into text |
| `templates/`, `static/` | The chat page |

## Limits

- AI can make mistakes. Check anything important with the school.
- Staff names, Google Sites, and files that need a sign-in aren't collected.
- Each question costs a small amount of OpenAI credit. Set a monthly budget in
  your OpenAI account.
- It's meant to run on your own computer. A public version would need a production
  web server and a limit on questions per visitor.
