/**
 * FormGuard AI - Frontend UX enhancements
 * Handles loading states, double-submit prevention, and file size/format hints.
 */
document.addEventListener("DOMContentLoaded", function () {
    // 1. Show loading spinner on forms with data-loading="true"
    document.querySelectorAll("form[data-loading='true']").forEach(function (form) {
        form.addEventListener("submit", function () {
            const submitBtn = form.querySelector("button[type='submit']");
            if (submitBtn && !submitBtn.disabled) {
                submitBtn.disabled = true;
                const loadingText = submitBtn.getAttribute("data-loading-text") || "Processing...";
                submitBtn.innerHTML =
                    '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>' +
                    loadingText;
            }
        });
    });

    // 2. Client-side file size & extension preview on file inputs
    document.querySelectorAll("input[type='file'][data-max-mb]").forEach(function (input) {
        input.addEventListener("change", function () {
            const maxMb = parseFloat(input.getAttribute("data-max-mb") || "5");
            const allowedRaw = (input.getAttribute("data-allowed") || "pdf,jpg,jpeg,png").toLowerCase();
            const allowedExts = allowedRaw.split(",").map(function (s) {
                return s.trim();
            });
            const feedbackId = input.getAttribute("data-feedback-id");
            const feedbackEl = feedbackId ? document.getElementById(feedbackId) : null;
            if (!feedbackEl) return;

            if (!input.files || input.files.length === 0) {
                feedbackEl.innerHTML = "";
                return;
            }

            const messages = [];
            Array.from(input.files).forEach(function (file) {
                const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
                const sizeMb = file.size / (1024 * 1024);
                if (!allowedExts.includes(ext)) {
                    messages.push(
                        '<span class="text-danger"><i class="bi bi-x-circle me-1"></i>' +
                            file.name +
                            ": unsupported format ." +
                            ext.toUpperCase() +
                            "</span>"
                    );
                } else if (sizeMb > maxMb) {
                    messages.push(
                        '<span class="text-danger"><i class="bi bi-x-circle me-1"></i>' +
                            file.name +
                            ": " +
                            sizeMb.toFixed(2) +
                            " MB exceeds " +
                            maxMb +
                            " MB</span>"
                    );
                } else {
                    messages.push(
                        '<span class="text-success"><i class="bi bi-check-circle me-1"></i>' +
                            file.name +
                            " (" +
                            (file.size / 1024).toFixed(1) +
                            " KB) ready</span>"
                    );
                }
            });
            feedbackEl.innerHTML = messages.join("<br>");
        });
    });
});
