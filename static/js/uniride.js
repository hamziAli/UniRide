/* UniRide: Ride-Share Hub — Client Behavior (Progressive Enhancement) */

(function () {
    "use strict";

    function initPickupToggle(selectId, wrapperId) {
        var selectEl = document.getElementById(selectId);
        var wrapperEl = document.getElementById(wrapperId);
        if (!selectEl || !wrapperEl) return;

        function syncVisibility() {
            if (selectEl.value === "custom") {
                wrapperEl.classList.remove("d-none");
            } else {
                wrapperEl.classList.add("d-none");
            }
        }
        selectEl.addEventListener("change", syncVisibility);
        syncVisibility();
    }

    function initBookingPriceCalculator() {
        var seatsInput = document.getElementById("id_seats");
        var totalDisplay = document.getElementById("booking-total-preview");
        if (!seatsInput || !totalDisplay) return;

        var pricePerSeat = parseInt(totalDisplay.getAttribute("data-price-per-seat") || "0", 10);
        function updateTotal() {
            var count = parseInt(seatsInput.value || "1", 10);
            if (isNaN(count) || count < 1) count = 1;
            var total = count * pricePerSeat;
            totalDisplay.textContent = "Rs. " + total.toLocaleString();
        }
        seatsInput.addEventListener("input", updateTotal);
        seatsInput.addEventListener("change", updateTotal);
        updateTotal();
    }

    function initSubmitDisableGuard() {
        document.querySelectorAll("form[data-disable-on-submit]").forEach(function (form) {
            form.addEventListener("submit", function () {
                var btns = form.querySelectorAll('button[type="submit"]');
                btns.forEach(function (btn) {
                    if (btn.disabled) return;
                    btn.setAttribute("data-original-html", btn.innerHTML);
                    btn.disabled = true;
                    btn.innerHTML =
                        '<span class="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true"></span>Processing...';
                });
            });
        });

        // Re-enable buttons if user navigates back via browser bfcache
        window.addEventListener("pageshow", function () {
            document.querySelectorAll("form[data-disable-on-submit] button[type='submit']").forEach(function (btn) {
                var orig = btn.getAttribute("data-original-html");
                if (orig) {
                    btn.innerHTML = orig;
                    btn.disabled = false;
                }
            });
        });
    }

    function initConfirmModal() {
        var modalEl = document.getElementById("unirideConfirmModal");
        if (!modalEl || typeof bootstrap === "undefined") return;

        var modalInstance = new bootstrap.Modal(modalEl);
        var titleEl = document.getElementById("confirmModalTitle");
        var bodyEl = document.getElementById("confirmModalBody");
        var reasonWrap = document.getElementById("confirmModalReasonWrap");
        var reasonInput = document.getElementById("confirmModalReasonInput");
        var reasonLabel = document.getElementById("confirmModalReasonLabel");
        var formEl = document.getElementById("confirmModalForm");
        var submitBtn = document.getElementById("confirmModalSubmitBtn");

        document.querySelectorAll("[data-confirm-action]").forEach(function (trigger) {
            trigger.addEventListener("click", function () {
                var actionUrl = trigger.getAttribute("data-confirm-action");
                var title = trigger.getAttribute("data-confirm-title") || "Confirm Action";
                var body = trigger.getAttribute("data-confirm-body") || "Are you sure you want to proceed?";
                var btnText = trigger.getAttribute("data-confirm-btn-text") || "Confirm";
                var btnClass = trigger.getAttribute("data-confirm-btn-class") || "btn-danger";
                var requireReason = trigger.getAttribute("data-confirm-require-reason") === "true";
                var showReason = trigger.getAttribute("data-confirm-show-reason") === "true" || requireReason;
                var reasonTitle = trigger.getAttribute("data-confirm-reason-label") || "Reason (optional)";

                formEl.setAttribute("action", actionUrl);
                titleEl.textContent = title;
                bodyEl.textContent = body;
                submitBtn.textContent = btnText;
                submitBtn.className = "btn " + btnClass;
                submitBtn.disabled = false;

                // Clear previous extra hidden fields
                formEl.querySelectorAll("input[data-extra-hidden]").forEach(function (el) {
                    el.remove();
                });

                var extraParamsRaw = trigger.getAttribute("data-confirm-extra");
                if (extraParamsRaw) {
                    try {
                        var extraObj = JSON.parse(extraParamsRaw);
                        Object.keys(extraObj).forEach(function (key) {
                            var hidden = document.createElement("input");
                            hidden.type = "hidden";
                            hidden.name = key;
                            hidden.value = extraObj[key];
                            hidden.setAttribute("data-extra-hidden", "1");
                            formEl.appendChild(hidden);
                        });
                    } catch (err) {
                        // ignore invalid JSON
                    }
                }

                if (showReason) {
                    reasonWrap.classList.remove("d-none");
                    reasonLabel.textContent = reasonTitle;
                    reasonInput.value = "";
                    reasonInput.required = requireReason;
                } else {
                    reasonWrap.classList.add("d-none");
                    reasonInput.value = "";
                    reasonInput.required = false;
                }

                modalInstance.show();
            });
        });
    }

    function initMessageCounter() {
        var textarea = document.getElementById("id_body");
        var counter = document.getElementById("msg-char-counter");
        if (!textarea || !counter) return;

        function update() {
            counter.textContent = textarea.value.length + " / 1000";
        }
        textarea.addEventListener("input", update);
        update();
    }

    function escapeHtml(text) {
        var div = document.createElement("div");
        div.appendChild(document.createTextNode(text));
        return div.innerHTML;
    }

    function initPolling() {
        var bodyEl = document.body;
        if (bodyEl.getAttribute("data-user-authenticated") !== "true") return;

        var intervalSec = parseInt(bodyEl.getAttribute("data-poll-interval") || "30", 10);
        if (isNaN(intervalSec) || intervalSec < 10) intervalSec = 30;

        var notifUrl = bodyEl.getAttribute("data-notifications-poll-url");
        var msgUrl = bodyEl.getAttribute("data-messages-poll-url");
        var notifBadge = document.getElementById("nav-notif-badge");
        var msgBadge = document.getElementById("nav-msg-badge");
        var mobileNotifBadge = document.getElementById("mobile-notif-badge");
        var mobileMsgBadge = document.getElementById("mobile-msg-badge");
        var chatBox = document.getElementById("ride-chat-box");

        function updateBadge(badgeEl, count) {
            if (!badgeEl) return;
            badgeEl.textContent = count > 99 ? "99+" : String(count);
            if (count > 0) {
                badgeEl.classList.remove("d-none");
            } else {
                badgeEl.classList.add("d-none");
            }
        }

        function pollOnce() {
            if (notifUrl) {
                fetch(notifUrl, { credentials: "same-origin" })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (data) {
                        if (data && typeof data.unread_notifications === "number") {
                            updateBadge(notifBadge, data.unread_notifications);
                            updateBadge(mobileNotifBadge, data.unread_notifications);
                        }
                    })
                    .catch(function () {});
            }

            if (msgUrl) {
                var targetUrl = msgUrl;
                if (chatBox) {
                    var rideId = chatBox.getAttribute("data-ride-id");
                    var travelerId = chatBox.getAttribute("data-traveler-id");
                    var lastId = chatBox.getAttribute("data-last-msg-id") || "0";
                    targetUrl += "?ride_id=" + encodeURIComponent(rideId) +
                        "&traveler_id=" + encodeURIComponent(travelerId) +
                        "&last_id=" + encodeURIComponent(lastId);
                }

                fetch(targetUrl, { credentials: "same-origin" })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (data) {
                        if (!data) return;
                        if (typeof data.unread_messages === "number") {
                            updateBadge(msgBadge, data.unread_messages);
                            updateBadge(mobileMsgBadge, data.unread_messages);
                        }
                        if (chatBox && Array.isArray(data.new_messages) && data.new_messages.length > 0) {
                            var emptyPlaceholder = document.getElementById("chat-empty-state");
                            if (emptyPlaceholder) emptyPlaceholder.remove();

                            data.new_messages.forEach(function (m) {
                                var wrapper = document.createElement("div");
                                wrapper.className = "mb-3 d-flex flex-column";

                                var bubble = document.createElement("div");
                                var cls = "ur-msg-bubble " + (m.is_self ? "ur-msg-self" : "ur-msg-other");
                                if (m.is_broadcast) cls += " ur-msg-broadcast";
                                bubble.className = cls;

                                var meta = '<div class="small fw-semibold mb-1">' + escapeHtml(m.sender_name);
                                if (m.is_broadcast) {
                                    meta += ' <span class="badge bg-info text-dark ms-1">Broadcast</span>';
                                }
                                meta += "</div>";
                                var bodyHtml = "<div>" + escapeHtml(m.body).replace(/\n/g, "<br>") + "</div>";
                                var timeCls = m.is_self ? "text-white-50" : "text-muted";
                                var timeHtml = '<div class="small mt-1 ' + timeCls + '">' + escapeHtml(m.sent_at) + "</div>";
                                bubble.innerHTML = meta + bodyHtml + timeHtml;
                                wrapper.appendChild(bubble);
                                chatBox.appendChild(wrapper);
                                chatBox.setAttribute("data-last-msg-id", String(m.id));
                            });
                            chatBox.scrollTop = chatBox.scrollHeight;
                        }
                    })
                    .catch(function () {});
            }
        }

        if (chatBox) {
            chatBox.scrollTop = chatBox.scrollHeight;
        }
        setInterval(pollOnce, intervalSec * 1000);
    }

    document.addEventListener("DOMContentLoaded", function () {
        initPickupToggle("id_filter_pickup_choice", "filter-pickup-custom-wrap");
        initPickupToggle("id_ride_pickup_choice", "ride-pickup-custom-wrap");
        initBookingPriceCalculator();
        initSubmitDisableGuard();
        initConfirmModal();
        initMessageCounter();
        initPolling();
    });
})();
