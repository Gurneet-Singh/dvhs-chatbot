"""Web server for the chat page."""

import json
import socket
from pathlib import Path

import openai
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request

import database
from chatbot import get_reply

VERSION = 7
PORT = 5001

MAX_QUESTION_LENGTH = 1000
MAX_MESSAGE_LENGTH = 10000
MAX_HISTORY = 10

# An explicit path, because some editors run the app from a different folder.
load_dotenv(Path(__file__).resolve().with_name(".env"), override=True)

app = Flask(__name__)


@app.get("/")
def home():
    return render_template("index.html", max_length=MAX_QUESTION_LENGTH, version=VERSION)


@app.post("/api/chat")
def chat():
    body = request.get_json(silent=True)
    messages = recent_messages(body.get("messages") if isinstance(body, dict) else None)
    if not messages:
        return jsonify(error="Please type a question."), 400
    if len(messages[-1]["content"]) > MAX_QUESTION_LENGTH:
        return jsonify(error="That question is too long. Please shorten it."), 400
    return Response(stream_reply(messages), mimetype="application/x-ndjson")


def recent_messages(messages):
    """Return the latest messages, or [] unless they're valid and end with a question."""
    if not isinstance(messages, list):
        return []
    recent = []
    for message in messages[-MAX_HISTORY:]:
        if not isinstance(message, dict):
            return []
        role, content = message.get("role"), message.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            return []
        if content.strip():
            recent.append({"role": role, "content": content.strip()[:MAX_MESSAGE_LENGTH]})
    if not recent or recent[-1]["role"] != "user":
        return []
    return recent


def stream_reply(messages):
    """Yield the reply as lines of JSON, so the page can show it while it's written."""
    try:
        for event in get_reply(messages):
            if event.get("done") and not event["text"]:
                event = {"error": "The assistant came back with no answer. Please try again."}
            yield json.dumps(event) + "\n"
    except Exception as error:
        app.logger.exception("Couldn't answer")
        yield json.dumps({"error": error_message(error)}) + "\n"


def error_message(error):
    if isinstance(error, openai.AuthenticationError):
        return "OpenAI rejected the API key. Check OPENAI_API_KEY in .env."
    if isinstance(error, openai.RateLimitError):
        return ("The OpenAI account is out of credit or too busy. "
                "Check billing, or try again in a minute.")
    if isinstance(error, openai.APIError):
        return "Couldn't get an answer from OpenAI. Please try again."
    if isinstance(error, openai.OpenAIError):  # The base class is raised when there's no key.
        return ("No OpenAI API key found. Add OPENAI_API_KEY to the .env file, "
                "then restart the server.")
    return "Something went wrong. Please try again."


def port_in_use():
    with socket.socket() as connection:
        connection.settimeout(1)
        return connection.connect_ex(("127.0.0.1", PORT)) == 0


if __name__ == "__main__":
    # Windows lets two servers share a port, and the older one keeps answering.
    if port_in_use():
        raise SystemExit(f"Port {PORT} is already in use, probably by another copy of the chatbot. "
                         "Close the terminal it's running in and try again.")
    if not database.get_collection().count():
        print("The school database is empty. Run collect.py first for complete answers.")
    app.run(port=PORT)
