/**
 * FormGuard AI Assistant - Floating RAG Chatbot Widget
 * Connects to /api/v1/chatbot/history, /api/v1/chatbot/message, and /api/v1/chatbot/clear.
 */
document.addEventListener("DOMContentLoaded", function () {
    const toggleBtn = document.getElementById("fgChatbotToggle");
    const chatWin = document.getElementById("fgChatbotWindow");
    const closeBtn = document.getElementById("fgChatbotClose");
    const clearBtn = document.getElementById("fgChatbotClear");
    const messagesBox = document.getElementById("fgChatbotMessages");
    const suggestionsBox = document.getElementById("fgChatbotSuggestions");
    const appSelect = document.getElementById("fgChatbotAppSelect");
    const chatForm = document.getElementById("fgChatbotForm");
    const chatInput = document.getElementById("fgChatbotInput");
    const sendBtn = document.getElementById("fgChatbotSendBtn");

    if (!toggleBtn || !chatWin) return;

    const WELCOME_TEXT =
        "Hello! I am FormGuard AI Assistant. I can help you understand document requirements, application errors, and correction steps.";

    let initialized = false;

    function scrollToBottom() {
        messagesBox.scrollTop = messagesBox.scrollHeight;
    }

    function appendMessage(role, text, citations) {
        const wrapper = document.createElement("div");
        wrapper.className = role === "user" ? "fg-msg-user" : "fg-msg-assistant";

        const body = document.createElement("div");
        body.textContent = text;
        wrapper.appendChild(body);

        if (role === "assistant" && Array.isArray(citations) && citations.length > 0) {
            const citeRow = document.createElement("div");
            citeRow.className = "mt-2 d-flex flex-wrap gap-1";
            citations.forEach(function (c) {
                const code = typeof c === "string" ? c : c.source_id;
                if (!code) return;
                const badge = document.createElement("span");
                badge.className = "badge bg-primary-subtle text-primary";
                badge.textContent = code;
                citeRow.appendChild(badge);
            });
            wrapper.appendChild(citeRow);
        }

        messagesBox.appendChild(wrapper);
        scrollToBottom();
    }

    function showTypingIndicator() {
        removeTypingIndicator();
        const typing = document.createElement("div");
        typing.id = "fgChatbotTyping";
        typing.className = "fg-msg-assistant text-muted";
        typing.innerHTML =
            '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>Checking rules and application status...';
        messagesBox.appendChild(typing);
        scrollToBottom();
    }

    function removeTypingIndicator() {
        const existing = document.getElementById("fgChatbotTyping");
        if (existing) existing.remove();
    }

    function renderSuggestions(questions) {
        suggestionsBox.innerHTML = "";
        (questions || []).forEach(function (q) {
            const chip = document.createElement("button");
            chip.type = "button";
            chip.className = "fg-suggestion-chip";
            chip.textContent = q;
            chip.addEventListener("click", function () {
                sendChatMessage(q);
            });
            suggestionsBox.appendChild(chip);
        });
    }

    async function loadHistoryAndContext(preselectedAppId) {
        try {
            const resp = await fetch("/api/v1/chatbot/history");
            if (!resp.ok) return;
            const data = await resp.json();

            if (appSelect) {
                appSelect.innerHTML = '<option value="">General / Auto-detect Latest</option>';
                (data.applications || []).forEach(function (appItem) {
                    const opt = document.createElement("option");
                    opt.value = String(appItem.id);
                    opt.textContent = appItem.reference_code + " (" + appItem.overall_validation_status + ")";
                    appSelect.appendChild(opt);
                });
                if (preselectedAppId) {
                    appSelect.value = String(preselectedAppId);
                }
            }

            renderSuggestions(data.suggested_questions || []);

            messagesBox.innerHTML = "";
            appendMessage("assistant", WELCOME_TEXT, []);
            (data.history || []).forEach(function (item) {
                appendMessage(item.role, item.text, item.citations || []);
            });
            initialized = true;
        } catch (err) {
            if (!initialized) {
                messagesBox.innerHTML = "";
                appendMessage("assistant", WELCOME_TEXT, []);
            }
        }
    }

    async function sendChatMessage(rawText) {
        const message = (rawText || "").trim();
        if (!message) return;

        appendMessage("user", message, []);
        chatInput.value = "";
        chatInput.disabled = true;
        sendBtn.disabled = true;
        showTypingIndicator();

        const payload = { message: message };
        if (appSelect && appSelect.value) {
            payload.application_id = parseInt(appSelect.value, 10);
        }

        try {
            const resp = await fetch("/api/v1/chatbot/message", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            removeTypingIndicator();
            if (!resp.ok) {
                appendMessage("assistant", data.error || "Unable to process your question right now.", []);
            } else {
                appendMessage("assistant", data.reply, data.citations || []);
            }
        } catch (err) {
            removeTypingIndicator();
            appendMessage("assistant", "Network error while contacting FormGuard AI Assistant.", []);
        } finally {
            chatInput.disabled = false;
            sendBtn.disabled = false;
            chatInput.focus();
        }
    }

    window.openFormGuardChatbot = function (appId) {
        chatWin.classList.remove("d-none");
        sessionStorage.setItem("fg_chatbot_open", "1");
        if (!initialized || appId) {
            loadHistoryAndContext(appId);
        }
        setTimeout(function () {
            chatInput.focus();
        }, 100);
    };

    toggleBtn.addEventListener("click", function () {
        if (chatWin.classList.contains("d-none")) {
            window.openFormGuardChatbot();
        } else {
            chatWin.classList.add("d-none");
            sessionStorage.setItem("fg_chatbot_open", "0");
        }
    });

    closeBtn.addEventListener("click", function () {
        chatWin.classList.add("d-none");
        sessionStorage.setItem("fg_chatbot_open", "0");
    });

    if (clearBtn) {
        clearBtn.addEventListener("click", async function () {
            await fetch("/api/v1/chatbot/clear", { method: "POST" });
            messagesBox.innerHTML = "";
            appendMessage("assistant", WELCOME_TEXT, []);
        });
    }

    chatForm.addEventListener("submit", function (e) {
        e.preventDefault();
        sendChatMessage(chatInput.value);
    });

    if (sessionStorage.getItem("fg_chatbot_open") === "1") {
        window.openFormGuardChatbot();
    }
});
