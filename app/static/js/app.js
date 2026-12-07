/**
 * FormGuard AI - Frontend UX enhancements
 * Handles CSRF form token injection, loading states, upload progress, and pre-upload previews.
 */
document.addEventListener("DOMContentLoaded", function () {
    const csrfMeta = document.querySelector("meta[name='csrf-token']");
    const csrfToken = csrfMeta ? csrfMeta.getAttribute("content") : "";

    // 1. Inject CSRF hidden input into every HTML POST form
    if (csrfToken) {
        document.querySelectorAll("form").forEach(function (form) {
            const method = (form.getAttribute("method") || "GET").toUpperCase();
            if (method === "POST" && !form.querySelector("input[name='csrf_token']")) {
                const hidden = document.createElement("input");
                hidden.type = "hidden";
                hidden.name = "csrf_token";
                hidden.value = csrfToken;
                form.appendChild(hidden);
            }
        });
    }

    // 2. Show loading spinner & progress bar on forms with data-loading="true"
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
            const progressWrap = document.getElementById("uploadProgressContainer");
            if (progressWrap) {
                progressWrap.classList.remove("d-none");
            }
        });
    });

    // 3. Client-side file size, format hints & pre-submission document preview
    document.querySelectorAll("input[type='file'][data-max-mb]").forEach(function (input) {
        input.addEventListener("change", function () {
            const maxMb = parseFloat(input.getAttribute("data-max-mb") || "5");
            const allowedRaw = (input.getAttribute("data-allowed") || "pdf,jpg,jpeg,png").toLowerCase();
            const allowedExts = allowedRaw.split(",").map(function (s) {
                return s.trim();
            });
            const feedbackId = input.getAttribute("data-feedback-id");
            const feedbackEl = feedbackId ? document.getElementById(feedbackId) : null;
            const previewId = input.getAttribute("data-preview-id");
            const previewEl = previewId ? document.getElementById(previewId) : null;

            if (previewEl) {
                previewEl.innerHTML = "";
            }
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
                            " KB) ready for upload</span>"
                    );

                    // Render local preview before submission
                    if (previewEl) {
                        const objUrl = URL.createObjectURL(file);
                        if (["jpg", "jpeg", "png"].includes(ext)) {
                            const img = document.createElement("img");
                            img.src = objUrl;
                            img.alt = file.name;
                            img.className = "preview-thumb mt-2";
                            previewEl.appendChild(img);
                        } else if (ext === "pdf") {
                            const badge = document.createElement("div");
                            badge.className = "small mt-2 p-2 bg-white border rounded d-flex justify-content-between align-items-center";
                            badge.innerHTML =
                                '<span><i class="bi bi-file-earmark-pdf text-danger me-1"></i>PDF Preview Ready: ' +
                                file.name +
                                "</span>";
                            const link = document.createElement("a");
                            link.href = objUrl;
                            link.target = "_blank";
                            link.className = "btn btn-outline-primary btn-sm py-0";
                            link.textContent = "Preview PDF";
                            badge.appendChild(link);
                            previewEl.appendChild(badge);
                        }
                    }
                }
            });
            feedbackEl.innerHTML = messages.join("<br>");
        });
    });
});
