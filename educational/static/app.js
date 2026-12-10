(function () {
  "use strict";

  // Accessible mobile navigation toggle
  const navToggle = document.getElementById("nav-toggle");
  const siteNav = document.getElementById("site-nav");
  if (navToggle && siteNav) {
    navToggle.addEventListener("click", function () {
      const expanded = navToggle.getAttribute("aria-expanded") === "true";
      navToggle.setAttribute("aria-expanded", String(!expanded));
      siteNav.classList.toggle("is-open", !expanded);
    });
  }

  // Client-side image size & type helper (server still enforces full validation)
  const imageInput = document.getElementById("image");
  const imageFeedback = document.getElementById("image-client-feedback");
  if (imageInput && imageFeedback) {
    imageInput.addEventListener("change", function () {
      imageFeedback.textContent = "";
      const file = imageInput.files && imageInput.files[0];
      if (!file) return;
      const allowed = ["image/png", "image/jpeg", "image/webp"];
      if (!allowed.includes(file.type)) {
        imageFeedback.textContent = "Please choose a PNG, JPG, or WebP image file.";
        imageInput.value = "";
        return;
      }
      if (file.size > 2 * 1024 * 1024) {
        imageFeedback.textContent = "Image must be 2 MB or smaller.";
        imageInput.value = "";
        return;
      }
      imageFeedback.textContent = "Selected: " + file.name + " (" + Math.round(file.size / 1024) + " KB)";
    });
  }

  // Dynamic verification Q&A builder on Found Item form
  const qaContainer = document.getElementById("qa-container");
  const addQaBtn = document.getElementById("add-qa-btn");
  if (qaContainer && addQaBtn) {
    addQaBtn.addEventListener("click", function () {
      const count = qaContainer.querySelectorAll(".qa-pair").length + 1;
      if (count > 5) return;

      const wrapper = document.createElement("div");
      wrapper.className = "qa-pair";

      const qField = document.createElement("div");
      qField.className = "field";
      const qLabel = document.createElement("label");
      qLabel.setAttribute("for", "question_" + count);
      qLabel.textContent = "Private Verification Question #" + count;
      const qInput = document.createElement("input");
      qInput.type = "text";
      qInput.id = "question_" + count;
      qInput.name = "question";
      qInput.maxLength = 200;
      qInput.placeholder = "e.g., What is written inside the cover?";
      qField.appendChild(qLabel);
      qField.appendChild(qInput);

      const aField = document.createElement("div");
      aField.className = "field";
      const aLabel = document.createElement("label");
      aLabel.setAttribute("for", "expected_answer_" + count);
      aLabel.textContent = "Expected Answer #" + count + " (kept private)";
      const aInput = document.createElement("input");
      aInput.type = "text";
      aInput.id = "expected_answer_" + count;
      aInput.name = "expected_answer";
      aInput.maxLength = 200;
      aInput.placeholder = "e.g., Physics 101";
      aField.appendChild(aLabel);
      aField.appendChild(aInput);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-secondary btn-sm";
      removeBtn.textContent = "Remove question #" + count;
      removeBtn.addEventListener("click", function () {
        wrapper.remove();
      });

      wrapper.appendChild(qField);
      wrapper.appendChild(aField);
      wrapper.appendChild(removeBtn);
      qaContainer.appendChild(wrapper);
      qInput.focus();
    });
  }


  // Local FAQ helper; no external AI service or private report data is used.
  const chatToggle = document.getElementById("help-chat-toggle");
  const chatPanel = document.getElementById("help-chat-panel");
  const chatClose = document.getElementById("help-chat-close");
  const chatForm = document.getElementById("help-chat-form");
  const chatInput = document.getElementById("help-chat-input");
  const chatMessages = document.getElementById("help-chat-messages");

  function setChatOpen(open) {
    if (!chatPanel || !chatToggle) return;
    chatPanel.hidden = !open;
    chatToggle.setAttribute("aria-expanded", String(open));
    if (open && chatInput) chatInput.focus();
    if (!open) chatToggle.focus();
  }

  function addChatMessage(text, sender) {
    const message = document.createElement("p");
    message.className = "chat-message " + (sender === "user" ? "chat-user" : "chat-bot");
    message.textContent = text;
    chatMessages.appendChild(message);
    chatMessages.scrollTop = chatMessages.scrollHeight;
  }

  function getChatReply(question) {
    const q = question.toLowerCase();
    if (/report|submit|lost something|found something/.test(q)) return "Choose “I Lost Something” or “I Found Something” in the menu. Add the item type, a useful public description, when and where it was lost or found, then submit. Keep one ownership clue private.";
    if (/match|search|find.*item|similar/.test(q)) return "Open “Possible Matches” to review suggested leads. The app compares item details, time, and location. A match is only a suggestion, not proof of ownership.";
    if (/verify|owner|claim|question/.test(q)) return "To claim a found item, answer the private verification question in the verification flow. A moderator reviews the claim before a handoff is approved.";
    if (/return|pickup|handoff|collect/.test(q)) return "After a moderator approves the claim, follow the handoff instructions shown in the app. Avoid posting your phone number or exact pickup details publicly.";
    if (/photo|image|picture|upload/.test(q)) return "You can attach a PNG, JPG, or WebP item photo up to 2 MB. Avoid photos that reveal private information such as an ID number or home address.";
    if (/privacy|private|safe|personal|contact/.test(q)) return "Public listings hide contact details and private ownership answers. This prototype uses demo data and a demo moderator role, so don’t enter real sensitive information.";
    if (/hello|hi|hey/.test(q)) return "Hi! I can explain how to report an item, check suggested matches, verify ownership, or arrange a return. What would you like help with?";
    return "I can help with reports, possible matches, ownership verification, photos, privacy, and returns. Try a suggested question or choose a section from the menu.";
  }

  if (chatToggle && chatPanel) chatToggle.addEventListener("click", function () { setChatOpen(chatPanel.hidden); });
  if (chatClose) chatClose.addEventListener("click", function () { setChatOpen(false); });
  if (chatForm && chatInput && chatMessages) {
    chatForm.addEventListener("submit", function (event) {
      event.preventDefault();
      const question = chatInput.value.trim();
      if (!question) return;
      addChatMessage(question, "user");
      chatInput.value = "";
      window.setTimeout(function () { addChatMessage(getChatReply(question), "bot"); }, 180);
    });
    document.querySelectorAll("[data-chat-prompt]").forEach(function (button) {
      button.addEventListener("click", function () {
        const question = button.getAttribute("data-chat-prompt");
        addChatMessage(question, "user");
        addChatMessage(getChatReply(question), "bot");
      });
    });
  }
})();

