(() => {
    if (document.body.dataset.page !== "dashboard") {
        return;
    }

    const logList = document.getElementById("logList");
    const logCount = document.getElementById("logCount");
    const socketState = document.getElementById("socketState");
    const alertsTodayMetric = document.getElementById("alertsTodayMetric");
    const activeStreamMetric = document.getElementById("activeStreamMetric");
    const offlineMetric = document.getElementById("offlineMetric");
    const totalCameraMetric = document.getElementById("totalCameraMetric");
    const deviceCountChip = document.getElementById("deviceCountChip");
    const currentTime = document.getElementById("currentTime");

    const updateClock = () => {
        if (!currentTime) return;
        const now = new Date();
        currentTime.textContent = now.toLocaleTimeString("vi-VN", {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
        });
    };

    const syncLogCount = () => {
        if (!logCount || !logList) return;
        logCount.textContent = String(logList.children.length);
    };

    const createLogItem = (log) => {
        const article = document.createElement("article");
        article.className = `log-item level-${log.level || "info"}`;

        const header = document.createElement("div");
        header.className = "log-head";

        const title = document.createElement("strong");
        title.textContent = log.event_type || "event";

        const time = document.createElement("span");
        time.textContent = log.created_at || "just now";

        const body = document.createElement("p");
        body.textContent = log.message || "";

        header.appendChild(title);
        header.appendChild(time);
        article.appendChild(header);
        article.appendChild(body);
        return article;
    };

    const prependLog = (log) => {
        if (!logList) return;
        logList.prepend(createLogItem(log));
        while (logList.children.length > 18) {
            logList.removeChild(logList.lastElementChild);
        }
        if (log.event_type === "unknown_detected" && alertsTodayMetric) {
            alertsTodayMetric.textContent = String(Number(alertsTodayMetric.textContent || 0) + 1);
        }
        syncLogCount();
    };

    const updateCameraCard = (camera) => {
        const card = document.querySelector(`[data-camera-id="${camera.id}"]`);
        if (!card) return;

        const status = card.querySelector(".camera-status");
        const recording = card.querySelector(".camera-recording");
        const lastFrame = card.querySelector(".last-frame");
        const recordingHint = card.querySelector(".recording-hint");
        const toggleButton = card.querySelector("button");

        if (status) {
            status.textContent = camera.status || "idle";
            status.className = `status-pill camera-status status-${camera.status || "idle"}`;
        }

        if (recording) {
            recording.textContent = camera.recording ? "Alert Active" : "Idle";
            recording.className = `recording-pill camera-recording${camera.recording ? " is-on" : ""}`;
        }

        if (lastFrame) {
            lastFrame.textContent = camera.last_frame_at || "Dang cho du lieu";
        }

        if (recordingHint) {
            recordingHint.textContent = camera.recording_path
                ? `Dang ghi vao ${camera.recording_path}`
                : `Video se duoc luu vao storage/recordings/camera_${camera.id}/`;
        }

        if (toggleButton && typeof camera.is_active === "boolean") {
            toggleButton.textContent = camera.is_active ? "Tat camera" : "Bat camera";
        }
    };

    const refreshState = async () => {
        try {
            const response = await fetch("/api/dashboard/state", { credentials: "same-origin" });
            if (!response.ok) return;
            const data = await response.json();
            const totalCount = data.cameras.length;
            const onlineCount = data.cameras.filter((camera) => camera.status === "online").length;
            const offlineCount = data.cameras.filter((camera) => camera.status !== "online").length;

            if (totalCameraMetric) {
                totalCameraMetric.textContent = String(totalCount);
            }
            if (activeStreamMetric) {
                activeStreamMetric.textContent = String(onlineCount);
            }
            if (offlineMetric) {
                offlineMetric.textContent = String(offlineCount);
            }
            if (deviceCountChip) {
                deviceCountChip.textContent = `${totalCount} devices`;
            }

            data.cameras.forEach(updateCameraCard);
        } catch (_error) {
        }
    };

    const bindQuickActions = () => {
        document.querySelectorAll("[data-scroll-target]").forEach((button) => {
            button.addEventListener("click", () => {
                const targetId = button.getAttribute("data-scroll-target");
                if (!targetId) return;
                const target = document.getElementById(targetId);
                if (!target) return;
                target.scrollIntoView({ behavior: "smooth", block: "start" });
            });
        });
    };

    let socket;
    let pingTimer;

    const connectSocket = () => {
        const protocol = window.location.protocol === "https:" ? "wss" : "ws";
        socket = new WebSocket(`${protocol}://${window.location.host}/ws/logs`);

        socket.addEventListener("open", () => {
            if (socketState) socketState.textContent = "Realtime dang online";
            clearInterval(pingTimer);
            pingTimer = window.setInterval(() => {
                if (socket.readyState === WebSocket.OPEN) {
                    socket.send("ping");
                }
            }, 20000);
        });

        socket.addEventListener("message", (event) => {
            try {
                const data = JSON.parse(event.data);
                if (data.kind === "log") {
                    prependLog(data.payload);
                }
                if (data.kind === "camera_state") {
                    updateCameraCard(data.payload);
                    refreshState();
                }
            } catch (_error) {
            }
        });

        socket.addEventListener("close", () => {
            if (socketState) socketState.textContent = "Realtime dang thu ket noi lai";
            clearInterval(pingTimer);
            window.setTimeout(connectSocket, 1800);
        });
    };

    updateClock();
    window.setInterval(updateClock, 1000);
    bindQuickActions();
    syncLogCount();
    connectSocket();
    refreshState();
    window.setInterval(refreshState, 6000);
})();
