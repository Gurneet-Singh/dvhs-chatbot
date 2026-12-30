const chat = document.getElementById("chat");
const welcome = document.getElementById("welcome");
const form = document.getElementById("form");
const questionBox = document.getElementById("question");
const sendButton = document.getElementById("send");

let messages = []; // The conversation so far. It's lost when the page reloads.
let isWaiting = false;
let autoScroll = true;

async function ask(question) {
  question = question.trim();
  if (!question || isWaiting) return;

  // "New chat" replaces messages, so a reply to an old conversation can be ignored.
  const conversation = messages;
  setWaiting(true);
  welcome.hidden = true;
  chat.querySelectorAll(".follow-ups").forEach((row) => row.remove());
  const questionRow = addMessage("user", question);
  const replyRow = addMessage("assistant");
  const reply = replyRow.firstChild;
  showStatus(reply, "Thinking");
  autoScroll = true;
  scrollToReply(questionRow);
  setQuestion("");

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: [...conversation, { role: "user", content: question }] }),
    });
    if (!response.ok) throw new Error((await response.json()).error);

    let isFinished = false;
    for await (const event of readEvents(response)) {
      if (conversation !== messages) return;
      if (event.error) throw new Error(event.error);
      if (event.status) showStatus(reply, event.status);
      if (event.text) {
        reply.replaceChildren();
        addMarkdown(reply, event.text);
      }
      if (event.done) {
        isFinished = true;
        messages.push({ role: "user", content: question }, { role: "assistant", content: event.text });
        addFollowUps(event.follow_ups);
      }
      scrollToReply(questionRow);
    }
    if (!isFinished) throw new Error("The answer was cut off. Please try again.");
  } catch (error) {
    if (conversation !== messages) return;
    replyRow.remove();
    // fetch throws a TypeError when it can't connect, and a crashed server doesn't send JSON.
    const isServerDown = error instanceof TypeError || error instanceof SyntaxError;
    addMessage("error", isServerDown ? "Can't reach the server. Is it still running?" : error.message);
    scrollToReply(questionRow);
    if (!questionBox.value) setQuestion(question);
  } finally {
    if (conversation === messages) setWaiting(false);
  }
}

// The server sends one JSON event per line, but a chunk can end partway through a line.
async function* readEvents(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) {
      if (line) yield JSON.parse(line);
    }
  }
}

function setWaiting(value) {
  isWaiting = value;
  sendButton.disabled = value;
  chat.setAttribute("aria-busy", value); // Screen readers wait for the full answer.
}

function setQuestion(text) {
  questionBox.value = text;
  resizeQuestionBox();
}

function resizeQuestionBox() {
  questionBox.style.height = "auto";
  questionBox.style.height = `${questionBox.scrollHeight + 2}px`; // 2px for the border.
}

function addMessage(kind, text = "") {
  const row = addElement(chat, "div");
  row.className = `message ${kind}`;
  const bubble = addElement(row, "div");
  bubble.className = "bubble";
  bubble.textContent = text;
  return row;
}

function showStatus(bubble, status) {
  const current = bubble.querySelector(".status-text");
  if (current) { // Only change the words, so the dots don't restart.
    current.textContent = status;
    return;
  }
  bubble.replaceChildren();
  const loading = addElement(bubble, "div");
  loading.className = "loading";
  const dots = addElement(loading, "span");
  dots.className = "dots";
  for (let i = 0; i < 3; i++) addElement(dots, "i");
  const text = addElement(loading, "span");
  text.className = "status-text";
  text.textContent = status;
}

function addFollowUps(questions) {
  if (!questions.length) return;
  const row = addElement(chat, "div");
  row.className = "message follow-ups";
  for (const question of questions) {
    const button = addElement(row, "button");
    button.type = "button";
    button.textContent = question;
    button.addEventListener("click", () => ask(question));
  }
}

// Follows the answer down, but stops once the question reaches the top, so a
// long answer can be read from its beginning.
function scrollToReply(questionRow) {
  if (autoScroll) chat.scrollTop = Math.min(chat.scrollHeight, questionRow.offsetTop - 16);
}

function startNewChat() {
  messages = [];
  setWaiting(false);
  chat.querySelectorAll(".message").forEach((message) => message.remove());
  welcome.hidden = false;
  questionBox.focus();
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  ask(questionBox.value);
});

questionBox.addEventListener("input", resizeQuestionBox);
questionBox.addEventListener("keydown", (event) => {
  // isComposing is true while someone picks characters, such as in Chinese or Japanese.
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    ask(questionBox.value);
  }
});

document.getElementById("suggestions").addEventListener("click", (event) => {
  if (event.target.matches("button")) ask(event.target.textContent);
});

for (const type of ["wheel", "touchmove"]) {
  chat.addEventListener(type, () => { autoScroll = false; }, { passive: true });
}

document.getElementById("new-chat").addEventListener("click", startNewChat);
