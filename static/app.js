// ============================================
// CSRF Token
// ============================================
const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

// ============================================
// Encryption Key Management
// ============================================
const getOrCreateEncryptionKey = async () => {
  // crypto.subtle requires a secure context (HTTPS or localhost).
  // Gracefully skip encryption on plain HTTP so uploads still work.
  if (!globalThis.crypto?.subtle) return null;

  let keyB64 = sessionStorage.getItem("encryptionKey");
  if (keyB64) return keyB64;

  try {
    const key = await crypto.subtle.generateKey(
      { name: "AES-GCM", length: 256 },
      true,
      ["encrypt", "decrypt"]
    );
    const raw = await crypto.subtle.exportKey("raw", key);
    keyB64 = btoa(String.fromCharCode(...new Uint8Array(raw)))
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
    sessionStorage.setItem("encryptionKey", keyB64);
    return keyB64;
  } catch {
    return null;
  }
};

let encryptionKeyPromise = getOrCreateEncryptionKey();

// Returns extra headers for encryption — empty object if key unavailable (HTTP context).
const encKeyHeaders = (encKey) => encKey ? { "X-Encryption-Key": encKey } : {};

const encryptedDownload = async (url, filename) => {
  const encKey = await encryptionKeyPromise;
  const resp = await fetch(url, {
    headers: encKeyHeaders(encKey),
  });
  if (!resp.ok) {
    alert("Download failed: " + (await resp.text()));
    return;
  }
  const blob = await resp.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename || "download";
  document.body.appendChild(a);
  a.click();
  URL.revokeObjectURL(a.href);
  a.remove();
};

// Intercept all download links to /api/jobs/*/download/*
document.addEventListener("click", async (e) => {
  const link = e.target.closest("a[href^='/api/jobs/']");
  if (!link || !link.href.includes("/download/")) return;
  e.preventDefault();
  const filename = link.dataset.filename || link.textContent.trim() || "download";
  await encryptedDownload(link.getAttribute("href"), filename);
});

// ============================================
// SSE Helper - stream job progress with polling fallback
// ============================================
const streamJob = (jobId, token, onUpdate) => {
  if (typeof EventSource !== "undefined") {
    const es = new EventSource(`/api/jobs/${jobId}/stream?token=${encodeURIComponent(token)}`);
    es.onmessage = (event) => {
      const data = JSON.parse(event.data);
      onUpdate(data);
      if (data.status === "completed" || data.status === "failed") {
        es.close();
      }
    };
    es.onerror = () => {
      es.close();
      const poll = async () => {
        const response = await fetch(`/api/jobs/${jobId}?token=${encodeURIComponent(token)}`);
        const job = await response.json();
        onUpdate(job);
        if (job.status !== "completed" && job.status !== "failed") {
          setTimeout(poll, 2000);
        }
      };
      poll();
    };
  } else {
    const poll = async () => {
      const response = await fetch(`/api/jobs/${jobId}?token=${encodeURIComponent(token)}`);
      const job = await response.json();
      onUpdate(job);
      if (job.status !== "completed" && job.status !== "failed") {
        setTimeout(poll, 2000);
      }
    };
    poll();
  }
};

// ============================================
// Tab Switching
// ============================================
const tabs = document.querySelectorAll(".tab[data-tab]");
const tabPanels = document.querySelectorAll(".tab-panel");
const tabMobileSelect = document.getElementById("tabMobileSelect");

function switchTab(tabName) {
  tabs.forEach((t) => {
    t.classList.remove("active");
    t.setAttribute("aria-selected", "false");
  });
  tabPanels.forEach((p) => p.classList.remove("active"));

  const matchingTab = document.querySelector(`.tab[data-tab="${tabName}"]`);
  if (matchingTab) {
    matchingTab.classList.add("active");
    matchingTab.setAttribute("aria-selected", "true");
  }
  const panel = document.getElementById(tabName + "-panel");
  if (panel) panel.classList.add("active");

  if (tabMobileSelect && tabMobileSelect.value !== tabName) {
    tabMobileSelect.value = tabName;
  }
}

tabs.forEach((tab) => {
  tab.addEventListener("click", () => {
    if (tab.getAttribute("aria-disabled") === "true") return;
    switchTab(tab.dataset.tab);
  });
});

if (tabMobileSelect) {
  tabMobileSelect.addEventListener("change", () => {
    switchTab(tabMobileSelect.value);
  });
}

// ============================================
// OCR Tab Elements & State
// ============================================
const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("fileInput");
const fileList = document.getElementById("fileList");
const uploadForm = document.getElementById("uploadForm");
const statusMessage = document.getElementById("statusMessage");
const resultFilename = document.getElementById("resultFilename");
const resultStatus = document.getElementById("resultStatus");
const resultText = document.getElementById("resultText");
const downloadTxt = document.getElementById("downloadTxt");
const downloadJson = document.getElementById("downloadJson");
const downloadPdf = document.getElementById("downloadPdf");
const copyText = document.getElementById("copyText");
const progressFill = document.getElementById("progressFill");
const progressPercent = document.getElementById("progressPercent");
const progressTrack = document.querySelector("#ocr-panel .progress-track");

let selectedFiles = [];
let activeJobs = [];
let lastJobMode = "text";

// ============================================
// Image Converter Tab Elements & State
// ============================================
const imageDropzone = document.getElementById("imageDropzone");
const imageFileInput = document.getElementById("imageFileInput");
const imageFileList = document.getElementById("imageFileList");
const imageUploadForm = document.getElementById("imageUploadForm");
const imageStatusMessage = document.getElementById("imageStatusMessage");
const imageResultFilename = document.getElementById("imageResultFilename");
const imageResultStatus = document.getElementById("imageResultStatus");
const imageProgressFill = document.getElementById("imageProgressFill");
const imageProgressPercent = document.getElementById("imageProgressPercent");
const imagePreviewArea = document.getElementById("imagePreviewArea");
const qualitySlider = document.getElementById("qualitySlider");
const qualityValue = document.getElementById("qualityValue");
const brightnessSlider = document.getElementById("brightnessSlider");
const brightnessValue = document.getElementById("brightnessValue");
const contrastSlider = document.getElementById("contrastSlider");
const contrastValue = document.getElementById("contrastValue");

let selectedImageFiles = [];
let activeImageJobs = [];

// ============================================
// Document Converter Tab Elements & State
// ============================================
const documentDropzone = document.getElementById("documentDropzone");
const documentFileInput = document.getElementById("documentFileInput");
const documentFileList = document.getElementById("documentFileList");
const documentUploadForm = document.getElementById("documentUploadForm");
const documentStatusMessage = document.getElementById("documentStatusMessage");
const documentResultFilename = document.getElementById("documentResultFilename");
const documentResultStatus = document.getElementById("documentResultStatus");
const documentProgressFill = document.getElementById("documentProgressFill");
const documentProgressPercent = document.getElementById("documentProgressPercent");
const documentPreviewArea = document.getElementById("documentPreviewArea");

let selectedDocumentFiles = [];
let activeDocumentJobs = [];

// ============================================
// Audio Converter Tab Elements & State
// ============================================
const audioDropzone = document.getElementById("audioDropzone");
const audioFileInput = document.getElementById("audioFileInput");
const audioFileList = document.getElementById("audioFileList");
const audioUploadForm = document.getElementById("audioUploadForm");
const audioStatusMessage = document.getElementById("audioStatusMessage");
const audioResultFilename = document.getElementById("audioResultFilename");
const audioResultStatus = document.getElementById("audioResultStatus");
const audioProgressFill = document.getElementById("audioProgressFill");
const audioProgressPercent = document.getElementById("audioProgressPercent");
const audioPreviewArea = document.getElementById("audioPreviewArea");

let selectedAudioFiles = [];
let activeAudioJobs = [];

// ============================================
// Video Converter Tab Elements & State
// ============================================
const videoDropzone = document.getElementById("videoDropzone");
const videoFileInput = document.getElementById("videoFileInput");
const videoFileList = document.getElementById("videoFileList");
const videoUploadForm = document.getElementById("videoUploadForm");
const videoStatusMessage = document.getElementById("videoStatusMessage");
const videoResultFilename = document.getElementById("videoResultFilename");
const videoResultStatus = document.getElementById("videoResultStatus");
const videoProgressFill = document.getElementById("videoProgressFill");
const videoProgressPercent = document.getElementById("videoProgressPercent");
const videoPreviewArea = document.getElementById("videoPreviewArea");

let selectedVideoFiles = [];
let activeVideoJobs = [];

// ============================================
// OCR Tab Functions
// ============================================
const getSelectedMode = () =>
  uploadForm?.querySelector("input[name='mode']:checked")?.value || "text";

const getAvailabilityForMode = (mode) => {
  switch (mode) {
    case "ocr":
      return { txt: false, json: false, pdf: true, copy: false };
    case "both":
      return { txt: true, json: true, pdf: true, copy: true };
    default:
      return { txt: true, json: true, pdf: false, copy: true };
  }
};

const getDisabledReason = (mode, action, ready) => {
  if (ready) return "";
  const availability = getAvailabilityForMode(mode);
  if (!availability[action]) {
    if (action === "pdf") return "Run OCRd PDF or OCR + Text extraction.";
    if (action === "txt" || action === "copy") {
      return "Run Text extraction or OCR + Text extraction.";
    }
    if (action === "json") return "Run Text extraction or OCR + Text extraction.";
  }
  return "Run a job to enable this action.";
};

const renderFiles = (files) => {
  if (!fileList) return;
  fileList.innerHTML = "";
  [...files].forEach((file, index) => {
    const pill = document.createElement("div");
    pill.className = "file-pill";
    pill.dataset.fileIndex = index;
    const nameSpan = document.createElement("span");
    nameSpan.textContent = file.name;
    const sizeSpan = document.createElement("span");
    sizeSpan.className = "file-status";
    sizeSpan.textContent = `${Math.ceil(file.size / 1024)} KB`;
    pill.appendChild(nameSpan);
    pill.appendChild(sizeSpan);
    fileList.appendChild(pill);
  });
};

const updateFilePillStatus = (index, status, jobId = null) => {
  const pill = fileList?.querySelector(`[data-file-index="${index}"]`);
  if (pill) {
    const statusSpan = pill.querySelector(".file-status");
    if (statusSpan) {
      if (status === "Done" && jobId) {
        const available = getAvailabilityForMode(lastJobMode);
        const links = [];
        if (available.txt) links.push(`<a href="/api/jobs/${jobId}/download/txt" class="file-download-link">TXT</a>`);
        if (available.json) links.push(`<a href="/api/jobs/${jobId}/download/json" class="file-download-link">JSON</a>`);
        if (available.pdf) links.push(`<a href="/api/jobs/${jobId}/download/pdf" class="file-download-link">PDF</a>`);
        statusSpan.innerHTML = links.length > 0 ? links.join(" ") : "Done";
      } else {
        statusSpan.textContent = status;
      }
    }
  }
};

const setStatus = (message) => {
  if (statusMessage) statusMessage.textContent = message;
};

const setResultMeta = (name, status) => {
  if (resultFilename) resultFilename.textContent = name;
  if (resultStatus) resultStatus.textContent = status;
};

const setProgress = (value) => {
  const safeValue = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  if (progressFill) progressFill.style.width = `${safeValue}%`;
  if (progressPercent) progressPercent.textContent = `${Math.round(safeValue)}%`;
  if (progressTrack) progressTrack.setAttribute("aria-valuenow", String(Math.round(safeValue)));
};

const handleFiles = (files) => {
  if (!files || files.length === 0) return;
  selectedFiles = [...files];
  renderFiles(files);
};

const setActionState = (mode, jobId, accessToken, ready) => {
  if (!downloadTxt || !downloadJson || !downloadPdf || !copyText) return;
  const available = getAvailabilityForMode(mode);
  const enable = (action, isAvailable, setter) => {
    const isReady = Boolean(ready && jobId && accessToken && isAvailable);
    setter(isReady, isAvailable);
  };

  enable("txt", available.txt, (isReady) => {
    downloadTxt.href = isReady ? `/api/jobs/${jobId}/download/txt?token=${encodeURIComponent(accessToken)}` : "#";
    downloadTxt.setAttribute("aria-disabled", isReady ? "false" : "true");
    downloadTxt.title = isReady ? "Download TXT" : getDisabledReason(mode, "txt", false);
  });

  enable("json", available.json, (isReady) => {
    downloadJson.href = isReady ? `/api/jobs/${jobId}/download/json?token=${encodeURIComponent(accessToken)}` : "#";
    downloadJson.setAttribute("aria-disabled", isReady ? "false" : "true");
    downloadJson.title = isReady
      ? "Download JSON"
      : getDisabledReason(mode, "json", false);
  });

  enable("pdf", available.pdf, (isReady) => {
    downloadPdf.href = isReady ? `/api/jobs/${jobId}/download/pdf?token=${encodeURIComponent(accessToken)}` : "#";
    downloadPdf.setAttribute("aria-disabled", isReady ? "false" : "true");
    downloadPdf.title = isReady ? "Download PDF" : getDisabledReason(mode, "pdf", false);
  });

  enable("copy", available.copy, (isReady) => {
    copyText.disabled = !isReady;
    copyText.setAttribute("aria-disabled", isReady ? "false" : "true");
    copyText.title = isReady ? "Copy text" : getDisabledReason(mode, "copy", false);
  });
};

const calculateOverallProgress = () => {
  if (activeJobs.length === 0) return 0;
  const totalProgress = activeJobs.reduce((sum, job) => sum + (job.progress || 0), 0);
  return totalProgress / activeJobs.length;
};

const updateOverallStatus = () => {
  const completed = activeJobs.filter((j) => j.status === "completed").length;
  const failed = activeJobs.filter((j) => j.status === "failed").length;
  const cancelled = activeJobs.filter((j) => j.status === "cancelled").length;
  const terminal = completed + failed + cancelled;
  const total = activeJobs.length;

  const stopBtn = document.getElementById("stopOcrJobs");
  if (stopBtn) stopBtn.style.display = terminal < total && total > 0 ? "inline-block" : "none";

  if (terminal === total && total > 0) {
    const parts = [];
    if (completed > 0) parts.push(`${completed} completed`);
    if (failed > 0) parts.push(`${failed} failed`);
    if (cancelled > 0) parts.push(`${cancelled} cancelled`);
    setStatus(parts.join(", ") + ".");
    setResultMeta(`${completed} file(s) processed`, completed > 0 ? "Done" : "Cancelled");
  } else {
    const processing = total - terminal;
    setStatus(`Processing ${processing} of ${total} file(s)...`);
    setResultMeta(`${completed}/${total} completed`, "Running");
  }

  setProgress(calculateOverallProgress());
};

const pollJob = async (jobIndex, jobId, accessToken, jobMode) => {
  const onUpdate = (job) => {
    const progress =
      typeof job.progress === "number" ? Math.min(100, Math.max(0, job.progress)) : 0;

    const isTerminal = ["completed", "failed", "cancelled"].includes(job.status);
    activeJobs[jobIndex].progress = isTerminal ? 100 : progress;
    activeJobs[jobIndex].status = job.status;
    activeJobs[jobIndex].result = job;

    if (job.status === "completed") {
      updateFilePillStatus(jobIndex, "Done", jobId, accessToken);
    } else if (job.status === "failed") {
      updateFilePillStatus(jobIndex, "Failed");
    } else if (job.status === "cancelled") {
      updateFilePillStatus(jobIndex, "Cancelled");
    } else {
      updateFilePillStatus(jobIndex, `${progress}%`);
    }

    updateOverallStatus();

    if (isTerminal) {
      (async () => {
        if (activeJobs.length === 1) {
          const lastCompleted = activeJobs.find((j) => j.status === "completed");
          if (lastCompleted) {
            setActionState(jobMode, lastCompleted.jobId, lastCompleted.accessToken, true);
            try {
              const ek = await encryptionKeyPromise;
              const resultResponse = await fetch(`/api/jobs/${lastCompleted.jobId}/result?token=${encodeURIComponent(lastCompleted.accessToken)}`, {
                headers: encKeyHeaders(ek),
              });
              const result = await resultResponse.json();
              resultText.value = result.final_text || "No text extracted.";
            } catch {
              resultText.value = "Could not fetch result.";
            }
          }
        } else {
          setActionState(jobMode, null, null, false);
          const completedJobs = activeJobs.filter((j) => j.status === "completed" && j.jobId);
          const allTexts = [];
          for (const completedJob of completedJobs) {
            try {
              const ek = await encryptionKeyPromise;
              const resultResponse = await fetch(`/api/jobs/${completedJob.jobId}/result?token=${encodeURIComponent(completedJob.accessToken)}`, {
                headers: encKeyHeaders(ek),
              });
              const result = await resultResponse.json();
              if (result.final_text) {
                allTexts.push(`--- ${completedJob.filename} ---\n${result.final_text}`);
              }
            } catch {
              // Skip failed fetches
            }
          }
          resultText.value = allTexts.length > 0
            ? allTexts.join("\n\n")
            : "No text extracted from files.";
        }
      })();
    }
  };

  // Try SSE first, fallback to polling
  if (typeof EventSource !== "undefined") {
    const es = new EventSource(`/api/jobs/${jobId}/stream?token=${encodeURIComponent(accessToken)}`);
    es.onmessage = (event) => {
      const data = JSON.parse(event.data);
      onUpdate(data);
      if (["completed", "failed", "cancelled"].includes(data.status)) {
        es.close();
      }
    };
    es.onerror = () => {
      es.close();
      // Fallback to polling
      const poll = async () => {
        const response = await fetch(`/api/jobs/${jobId}?token=${encodeURIComponent(accessToken)}`);
        const job = await response.json();
        onUpdate(job);
        if (!["completed", "failed", "cancelled"].includes(job.status)) {
          setTimeout(poll, 2000);
        }
      };
      poll();
    };
  } else {
    const poll = async () => {
      const response = await fetch(`/api/jobs/${jobId}`);
      const job = await response.json();
      onUpdate(job);
      if (!["completed", "failed", "cancelled"].includes(job.status)) {
        setTimeout(poll, 2000);
      }
    };
    poll();
  }
};

const submitFiles = async () => {
  if (!selectedFiles.length) {
    setStatus("Please choose file(s) first.");
    return;
  }

  lastJobMode = getSelectedMode();
  activeJobs = [];
  setProgress(0);
  setStatus(`Uploading ${selectedFiles.length} file(s)...`);
  setResultMeta("Uploading...", "Starting");
  setActionState(lastJobMode, null, false);

  for (let i = 0; i < selectedFiles.length; i++) {
    const file = selectedFiles[i];
    const formData = new FormData();
    formData.append("file", file);
    formData.set("mode", lastJobMode);
    formData.set("ocr_engine", "tesseract");
    formData.set("job_type", "ocr");
    formData.set("lang", uploadForm?.querySelector("select[name='lang']")?.value || "eng");

    updateFilePillStatus(i, "Uploading...");

    try {
      const encKey = await encryptionKeyPromise;
      const response = await fetch("/api/jobs", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken, ...encKeyHeaders(encKey) },
        body: formData,
      });
      const payload = await response.json();

      if (!response.ok) {
        activeJobs.push({
          jobId: null,
          fileIndex: i,
          filename: file.name,
          status: "failed",
          progress: 100,
          error: payload.error || "Upload failed",
        });
        updateFilePillStatus(i, "Failed");
      } else {
        activeJobs.push({
          jobId: payload.job_id,
          accessToken: payload.access_token,
          fileIndex: i,
          filename: file.name,
          status: "queued",
          progress: 0,
        });
        updateFilePillStatus(i, "Queued");
        pollJob(i, payload.job_id, payload.access_token, lastJobMode);
      }
    } catch (err) {
      activeJobs.push({
        jobId: null,
        fileIndex: i,
        filename: file.name,
        status: "failed",
        progress: 100,
        error: err.message,
      });
      updateFilePillStatus(i, "Failed");
    }
  }

  updateOverallStatus();
};

// ============================================
// Image Converter Tab Functions
// ============================================
const setImageStatus = (message) => {
  if (imageStatusMessage) imageStatusMessage.textContent = message;
};

const setImageResultMeta = (name, status) => {
  if (imageResultFilename) imageResultFilename.textContent = name;
  if (imageResultStatus) imageResultStatus.textContent = status;
};

const setImageProgress = (value) => {
  const safeValue = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  if (imageProgressFill) imageProgressFill.style.width = `${safeValue}%`;
  if (imageProgressPercent) imageProgressPercent.textContent = `${Math.round(safeValue)}%`;
};

const renderImageFiles = (files) => {
  if (!imageFileList) return;
  imageFileList.innerHTML = "";
  [...files].forEach((file, index) => {
    const pill = document.createElement("div");
    pill.className = "file-pill";
    pill.dataset.fileIndex = index;
    const nameSpan = document.createElement("span");
    nameSpan.textContent = file.name;
    const sizeSpan = document.createElement("span");
    sizeSpan.className = "file-status";
    sizeSpan.textContent = `${Math.ceil(file.size / 1024)} KB`;
    pill.appendChild(nameSpan);
    pill.appendChild(sizeSpan);
    imageFileList.appendChild(pill);
  });
};

const updateImageFilePillStatus = (index, status, jobId = null, accessToken = null) => {
  const pill = imageFileList?.querySelector(`[data-file-index="${index}"]`);
  if (pill) {
    const statusSpan = pill.querySelector(".file-status");
    if (statusSpan) {
      if (status === "Done" && jobId && accessToken) {
        statusSpan.innerHTML = `<a href="/api/jobs/${jobId}/download/image?token=${encodeURIComponent(accessToken)}" class="file-download-link image">Download</a>`;
      } else {
        statusSpan.textContent = status;
      }
    }
  }
};

const handleImageFiles = (files) => {
  if (!files || files.length === 0) return;
  selectedImageFiles = [...files];
  renderImageFiles(files);
};

const calculateImageOverallProgress = () => {
  if (activeImageJobs.length === 0) return 0;
  const totalProgress = activeImageJobs.reduce((sum, job) => sum + (job.progress || 0), 0);
  return totalProgress / activeImageJobs.length;
};

const updateImageOverallStatus = () => {
  const completed = activeImageJobs.filter((j) => j.status === "completed").length;
  const failed = activeImageJobs.filter((j) => j.status === "failed").length;
  const cancelled = activeImageJobs.filter((j) => j.status === "cancelled").length;
  const terminal = completed + failed + cancelled;
  const total = activeImageJobs.length;

  const stopBtn = document.getElementById("stopImageJobs");
  if (stopBtn) stopBtn.style.display = terminal < total && total > 0 ? "inline-block" : "none";

  if (terminal === total && total > 0) {
    setImageStatus(`${completed} converted, ${failed} failed, ${cancelled} cancelled.`);
    setImageResultMeta(`${completed} image(s) processed`, completed > 0 ? "Done" : "Cancelled");
  } else {
    const processing = total - terminal;
    setImageStatus(`Converting ${processing} of ${total} image(s)...`);
    setImageResultMeta(`${completed}/${total} completed`, "Running");
  }

  setImageProgress(calculateImageOverallProgress());
};

const pollImageJob = (jobIndex, jobId, accessToken) => {
  streamJob(jobId, accessToken, (job) => {
    const progress =
      typeof job.progress === "number" ? Math.min(100, Math.max(0, job.progress)) : 0;
    const isTerminal = ["completed", "failed", "cancelled"].includes(job.status);
    activeImageJobs[jobIndex].progress = isTerminal ? 100 : progress;
    activeImageJobs[jobIndex].status = job.status;
    activeImageJobs[jobIndex].result = job;
    if (job.status === "completed") {
      updateImageFilePillStatus(jobIndex, "Done", jobId, accessToken);
    } else if (job.status === "failed") {
      updateImageFilePillStatus(jobIndex, "Failed");
    } else if (job.status === "cancelled") {
      updateImageFilePillStatus(jobIndex, "Cancelled");
    } else {
      updateImageFilePillStatus(jobIndex, `${progress}%`);
    }
    updateImageOverallStatus();
  });
};

const submitImageFiles = async () => {
  if (!selectedImageFiles.length) {
    setImageStatus("Please choose image(s) first.");
    return;
  }

  activeImageJobs = [];
  setImageProgress(0);
  setImageStatus(`Uploading ${selectedImageFiles.length} image(s)...`);
  setImageResultMeta("Uploading...", "Starting");

  for (let i = 0; i < selectedImageFiles.length; i++) {
    const file = selectedImageFiles[i];
    const formData = new FormData(imageUploadForm);
    formData.set("file", file);
    formData.set("job_type", "image");

    // Convert brightness/contrast from 0-200 range to 0.0-2.0
    const brightness = parseFloat(formData.get("brightness") || "100") / 100;
    const contrast = parseFloat(formData.get("contrast") || "100") / 100;
    formData.set("brightness", brightness.toString());
    formData.set("contrast", contrast.toString());

    // Convert grayscale checkbox to string
    const grayscale = imageUploadForm?.querySelector("input[name='grayscale']")?.checked;
    formData.set("grayscale", grayscale ? "true" : "false");

    updateImageFilePillStatus(i, "Uploading...");

    try {
      const encKey = await encryptionKeyPromise;
      const response = await fetch("/api/jobs", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken, ...encKeyHeaders(encKey) },
        body: formData,
      });
      const payload = await response.json();

      if (!response.ok) {
        activeImageJobs.push({
          jobId: null,
          fileIndex: i,
          filename: file.name,
          status: "failed",
          progress: 100,
          error: payload.error || "Upload failed",
        });
        updateImageFilePillStatus(i, "Failed");
      } else {
        activeImageJobs.push({
          jobId: payload.job_id,
          accessToken: payload.access_token,
          fileIndex: i,
          filename: file.name,
          status: "queued",
          progress: 0,
        });
        updateImageFilePillStatus(i, "Queued");
        pollImageJob(i, payload.job_id, payload.access_token);
      }
    } catch (err) {
      activeImageJobs.push({
        jobId: null,
        fileIndex: i,
        filename: file.name,
        status: "failed",
        progress: 100,
        error: err.message,
      });
      updateImageFilePillStatus(i, "Failed");
    }
  }

  updateImageOverallStatus();
};

// ============================================
// Stop Jobs — shared utility
// ============================================
const stopJobs = async (jobs, pillStatusFn) => {
  const confirmed = confirm(
    "Stop all running jobs?\n\nThis will delete all uploaded files and partial results immediately. This cannot be undone."
  );
  if (!confirmed) return;

  const toStop = jobs.filter(
    (j) => j.jobId && !["completed", "failed", "cancelled"].includes(j.status)
  );

  for (const job of toStop) {
    try {
      await fetch(
        `/api/jobs/${job.jobId}?token=${encodeURIComponent(job.accessToken)}`,
        { method: "DELETE", headers: { "X-CSRFToken": csrfToken } }
      );
    } catch {
      // best-effort — server may already have cleaned up
    }
    job.status = "cancelled";
    job.progress = 100;
    if (pillStatusFn) pillStatusFn(job.fileIndex, "Cancelled");
  }
};

// ============================================
// OCR Tab Event Listeners
// ============================================
dropzone?.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropzone.classList.add("is-dragging");
});

dropzone?.addEventListener("dragleave", () => {
  dropzone.classList.remove("is-dragging");
});

dropzone?.addEventListener("drop", (event) => {
  event.preventDefault();
  dropzone.classList.remove("is-dragging");
  handleFiles(event.dataTransfer.files);
});

fileInput?.addEventListener("change", (event) => {
  handleFiles(event.target.files);
  event.target.value = "";
});

uploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitFiles();
});

copyText?.addEventListener("click", async () => {
  if (!resultText?.value) return;
  await navigator.clipboard.writeText(resultText.value);
  setStatus("Copied result text.");
});

uploadForm?.querySelectorAll("input[name='mode']").forEach((radio) => {
  radio.addEventListener("change", () => {
    setActionState(getSelectedMode(), null, false);
    setProgress(0);
  });
});

document.getElementById("stopOcrJobs")?.addEventListener("click", async () => {
  await stopJobs(activeJobs, updateFilePillStatus);
  updateOverallStatus();
});

// ============================================
// Image Converter Tab Event Listeners
// ============================================
imageDropzone?.addEventListener("dragover", (event) => {
  event.preventDefault();
  imageDropzone.classList.add("is-dragging");
});

imageDropzone?.addEventListener("dragleave", () => {
  imageDropzone.classList.remove("is-dragging");
});

imageDropzone?.addEventListener("drop", (event) => {
  event.preventDefault();
  imageDropzone.classList.remove("is-dragging");
  handleImageFiles(event.dataTransfer.files);
});

imageFileInput?.addEventListener("change", (event) => {
  handleImageFiles(event.target.files);
  event.target.value = "";
});

imageUploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitImageFiles();
});

// Slider value displays
qualitySlider?.addEventListener("input", (e) => {
  if (qualityValue) qualityValue.textContent = e.target.value;
});

brightnessSlider?.addEventListener("input", (e) => {
  if (brightnessValue) brightnessValue.textContent = e.target.value;
});

contrastSlider?.addEventListener("input", (e) => {
  if (contrastValue) contrastValue.textContent = e.target.value;
});

document.getElementById("stopImageJobs")?.addEventListener("click", async () => {
  await stopJobs(activeImageJobs, updateImageFilePillStatus);
  updateImageOverallStatus();
});

// ============================================
// Document Converter Tab Functions
// ============================================
const setDocumentStatus = (message) => {
  if (documentStatusMessage) documentStatusMessage.textContent = message;
};

const setDocumentResultMeta = (name, status) => {
  if (documentResultFilename) documentResultFilename.textContent = name;
  if (documentResultStatus) documentResultStatus.textContent = status;
};

const setDocumentProgress = (value) => {
  const safeValue = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  if (documentProgressFill) documentProgressFill.style.width = `${safeValue}%`;
  if (documentProgressPercent) documentProgressPercent.textContent = `${Math.round(safeValue)}%`;
};

const renderDocumentFiles = (files) => {
  if (!documentFileList) return;
  documentFileList.innerHTML = "";
  [...files].forEach((file, index) => {
    const pill = document.createElement("div");
    pill.className = "file-pill";
    pill.dataset.fileIndex = index;
    const nameSpan = document.createElement("span");
    nameSpan.textContent = file.name;
    const sizeSpan = document.createElement("span");
    sizeSpan.className = "file-status";
    sizeSpan.textContent = `${Math.ceil(file.size / 1024)} KB`;
    pill.appendChild(nameSpan);
    pill.appendChild(sizeSpan);
    documentFileList.appendChild(pill);
  });
};

const updateDocumentFilePillStatus = (index, status, jobId = null, accessToken = null) => {
  const pill = documentFileList?.querySelector(`[data-file-index="${index}"]`);
  if (pill) {
    const statusSpan = pill.querySelector(".file-status");
    if (statusSpan) {
      if (status === "Done" && jobId && accessToken) {
        statusSpan.innerHTML = `<a href="/api/jobs/${jobId}/download/document?token=${encodeURIComponent(accessToken)}" class="file-download-link document">Download</a>`;
      } else {
        statusSpan.textContent = status;
      }
    }
  }
};

const handleDocumentFiles = (files) => {
  if (!files || files.length === 0) return;
  selectedDocumentFiles = [...files];
  renderDocumentFiles(files);
};

const calculateDocumentOverallProgress = () => {
  if (activeDocumentJobs.length === 0) return 0;
  const totalProgress = activeDocumentJobs.reduce((sum, job) => sum + (job.progress || 0), 0);
  return totalProgress / activeDocumentJobs.length;
};

const updateDocumentOverallStatus = () => {
  const completed = activeDocumentJobs.filter((j) => j.status === "completed").length;
  const failed = activeDocumentJobs.filter((j) => j.status === "failed").length;
  const cancelled = activeDocumentJobs.filter((j) => j.status === "cancelled").length;
  const terminal = completed + failed + cancelled;
  const total = activeDocumentJobs.length;

  const stopBtn = document.getElementById("stopDocumentJobs");
  if (stopBtn) stopBtn.style.display = terminal < total && total > 0 ? "inline-block" : "none";

  if (terminal === total && total > 0) {
    setDocumentStatus(`${completed} converted, ${failed} failed, ${cancelled} cancelled.`);
    setDocumentResultMeta(`${completed} document(s) processed`, completed > 0 ? "Done" : "Cancelled");
  } else {
    const processing = total - terminal;
    setDocumentStatus(`Converting ${processing} of ${total} document(s)...`);
    setDocumentResultMeta(`${completed}/${total} completed`, "Running");
  }

  setDocumentProgress(calculateDocumentOverallProgress());
};

const pollDocumentJob = (jobIndex, jobId, accessToken) => {
  streamJob(jobId, accessToken, (job) => {
    const progress =
      typeof job.progress === "number" ? Math.min(100, Math.max(0, job.progress)) : 0;
    const isTerminal = ["completed", "failed", "cancelled"].includes(job.status);
    activeDocumentJobs[jobIndex].progress = isTerminal ? 100 : progress;
    activeDocumentJobs[jobIndex].status = job.status;
    activeDocumentJobs[jobIndex].result = job;
    if (job.status === "completed") {
      updateDocumentFilePillStatus(jobIndex, "Done", jobId, accessToken);
    } else if (job.status === "failed") {
      updateDocumentFilePillStatus(jobIndex, "Failed");
    } else if (job.status === "cancelled") {
      updateDocumentFilePillStatus(jobIndex, "Cancelled");
    } else {
      updateDocumentFilePillStatus(jobIndex, `${progress}%`);
    }
    updateDocumentOverallStatus();
  });
};

const submitDocumentFiles = async () => {
  if (!selectedDocumentFiles.length) {
    setDocumentStatus("Please choose document(s) first.");
    return;
  }

  activeDocumentJobs = [];
  setDocumentProgress(0);
  setDocumentStatus(`Uploading ${selectedDocumentFiles.length} document(s)...`);
  setDocumentResultMeta("Uploading...", "Starting");

  for (let i = 0; i < selectedDocumentFiles.length; i++) {
    const file = selectedDocumentFiles[i];
    const formData = new FormData(documentUploadForm);
    formData.set("file", file);
    formData.set("job_type", "document");

    updateDocumentFilePillStatus(i, "Uploading...");

    try {
      const encKey = await encryptionKeyPromise;
      const response = await fetch("/api/jobs", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken, ...encKeyHeaders(encKey) },
        body: formData,
      });
      const payload = await response.json();

      if (!response.ok) {
        activeDocumentJobs.push({
          jobId: null,
          fileIndex: i,
          filename: file.name,
          status: "failed",
          progress: 100,
          error: payload.error || "Upload failed",
        });
        updateDocumentFilePillStatus(i, "Failed");
      } else {
        activeDocumentJobs.push({
          jobId: payload.job_id,
          accessToken: payload.access_token,
          fileIndex: i,
          filename: file.name,
          status: "queued",
          progress: 0,
        });
        updateDocumentFilePillStatus(i, "Queued");
        pollDocumentJob(i, payload.job_id, payload.access_token);
      }
    } catch (err) {
      activeDocumentJobs.push({
        jobId: null,
        fileIndex: i,
        filename: file.name,
        status: "failed",
        progress: 100,
        error: err.message,
      });
      updateDocumentFilePillStatus(i, "Failed");
    }
  }

  updateDocumentOverallStatus();
};

// ============================================
// Audio Converter Tab Functions
// ============================================
const setAudioStatus = (message) => {
  if (audioStatusMessage) audioStatusMessage.textContent = message;
};

const setAudioResultMeta = (name, status) => {
  if (audioResultFilename) audioResultFilename.textContent = name;
  if (audioResultStatus) audioResultStatus.textContent = status;
};

const setAudioProgress = (value) => {
  const safeValue = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  if (audioProgressFill) audioProgressFill.style.width = `${safeValue}%`;
  if (audioProgressPercent) audioProgressPercent.textContent = `${Math.round(safeValue)}%`;
};

const renderAudioFiles = (files) => {
  if (!audioFileList) return;
  audioFileList.innerHTML = "";
  [...files].forEach((file, index) => {
    const pill = document.createElement("div");
    pill.className = "file-pill";
    pill.dataset.fileIndex = index;
    const nameSpan = document.createElement("span");
    nameSpan.textContent = file.name;
    const sizeSpan = document.createElement("span");
    sizeSpan.className = "file-status";
    sizeSpan.textContent = `${Math.ceil(file.size / 1024)} KB`;
    pill.appendChild(nameSpan);
    pill.appendChild(sizeSpan);
    audioFileList.appendChild(pill);
  });
};

const updateAudioFilePillStatus = (index, status, jobId = null, accessToken = null) => {
  const pill = audioFileList?.querySelector(`[data-file-index="${index}"]`);
  if (pill) {
    const statusSpan = pill.querySelector(".file-status");
    if (statusSpan) {
      if (status === "Done" && jobId && accessToken) {
        statusSpan.innerHTML = `<a href="/api/jobs/${jobId}/download/audio?token=${encodeURIComponent(accessToken)}" class="file-download-link audio">Download</a>`;
      } else {
        statusSpan.textContent = status;
      }
    }
  }
};

const handleAudioFiles = (files) => {
  if (!files || files.length === 0) return;
  selectedAudioFiles = [...files];
  renderAudioFiles(files);
};

const calculateAudioOverallProgress = () => {
  if (activeAudioJobs.length === 0) return 0;
  const totalProgress = activeAudioJobs.reduce((sum, job) => sum + (job.progress || 0), 0);
  return totalProgress / activeAudioJobs.length;
};

const updateAudioOverallStatus = () => {
  const completed = activeAudioJobs.filter((j) => j.status === "completed").length;
  const failed = activeAudioJobs.filter((j) => j.status === "failed").length;
  const cancelled = activeAudioJobs.filter((j) => j.status === "cancelled").length;
  const terminal = completed + failed + cancelled;
  const total = activeAudioJobs.length;

  const stopBtn = document.getElementById("stopAudioJobs");
  if (stopBtn) stopBtn.style.display = terminal < total && total > 0 ? "inline-block" : "none";

  if (terminal === total && total > 0) {
    setAudioStatus(`${completed} converted, ${failed} failed, ${cancelled} cancelled.`);
    setAudioResultMeta(`${completed} audio file(s) processed`, completed > 0 ? "Done" : "Cancelled");
  } else {
    const processing = total - terminal;
    setAudioStatus(`Converting ${processing} of ${total} audio file(s)...`);
    setAudioResultMeta(`${completed}/${total} completed`, "Running");
  }

  setAudioProgress(calculateAudioOverallProgress());
};

const pollAudioJob = (jobIndex, jobId, accessToken) => {
  streamJob(jobId, accessToken, (job) => {
    const progress =
      typeof job.progress === "number" ? Math.min(100, Math.max(0, job.progress)) : 0;
    const isTerminal = ["completed", "failed", "cancelled"].includes(job.status);
    activeAudioJobs[jobIndex].progress = isTerminal ? 100 : progress;
    activeAudioJobs[jobIndex].status = job.status;
    activeAudioJobs[jobIndex].result = job;
    if (job.status === "completed") {
      updateAudioFilePillStatus(jobIndex, "Done", jobId, accessToken);
    } else if (job.status === "failed") {
      updateAudioFilePillStatus(jobIndex, "Failed");
    } else if (job.status === "cancelled") {
      updateAudioFilePillStatus(jobIndex, "Cancelled");
    } else {
      updateAudioFilePillStatus(jobIndex, `${progress}%`);
    }
    updateAudioOverallStatus();
  });
};

const submitAudioFiles = async () => {
  if (!selectedAudioFiles.length) {
    setAudioStatus("Please choose audio/video file(s) first.");
    return;
  }

  activeAudioJobs = [];
  setAudioProgress(0);
  setAudioStatus(`Uploading ${selectedAudioFiles.length} file(s)...`);
  setAudioResultMeta("Uploading...", "Starting");

  for (let i = 0; i < selectedAudioFiles.length; i++) {
    const file = selectedAudioFiles[i];
    const formData = new FormData(audioUploadForm);
    formData.set("file", file);
    formData.set("job_type", "audio");

    updateAudioFilePillStatus(i, "Uploading...");

    try {
      const encKey = await encryptionKeyPromise;
      const response = await fetch("/api/jobs", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken, ...encKeyHeaders(encKey) },
        body: formData,
      });
      const payload = await response.json();

      if (!response.ok) {
        activeAudioJobs.push({
          jobId: null,
          fileIndex: i,
          filename: file.name,
          status: "failed",
          progress: 100,
          error: payload.error || "Upload failed",
        });
        updateAudioFilePillStatus(i, "Failed");
      } else {
        activeAudioJobs.push({
          jobId: payload.job_id,
          accessToken: payload.access_token,
          fileIndex: i,
          filename: file.name,
          status: "queued",
          progress: 0,
        });
        updateAudioFilePillStatus(i, "Queued");
        pollAudioJob(i, payload.job_id, payload.access_token);
      }
    } catch (err) {
      activeAudioJobs.push({
        jobId: null,
        fileIndex: i,
        filename: file.name,
        status: "failed",
        progress: 100,
        error: err.message,
      });
      updateAudioFilePillStatus(i, "Failed");
    }
  }

  updateAudioOverallStatus();
};

// ============================================
// Video Converter Tab Functions
// ============================================
const setVideoStatus = (message) => {
  if (videoStatusMessage) videoStatusMessage.textContent = message;
};

const setVideoResultMeta = (name, status) => {
  if (videoResultFilename) videoResultFilename.textContent = name;
  if (videoResultStatus) videoResultStatus.textContent = status;
};

const setVideoProgress = (value) => {
  const safeValue = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  if (videoProgressFill) videoProgressFill.style.width = `${safeValue}%`;
  if (videoProgressPercent) videoProgressPercent.textContent = `${Math.round(safeValue)}%`;
};

const renderVideoFiles = (files) => {
  if (!videoFileList) return;
  videoFileList.innerHTML = "";
  [...files].forEach((file, index) => {
    const pill = document.createElement("div");
    pill.className = "file-pill";
    pill.dataset.fileIndex = index;
    const nameSpan = document.createElement("span");
    nameSpan.textContent = file.name;
    const sizeSpan = document.createElement("span");
    sizeSpan.className = "file-status";
    sizeSpan.textContent = `${Math.ceil(file.size / 1024)} KB`;
    pill.appendChild(nameSpan);
    pill.appendChild(sizeSpan);
    videoFileList.appendChild(pill);
  });
};

const updateVideoFilePillStatus = (index, status, jobId = null, accessToken = null) => {
  const pill = videoFileList?.querySelector(`[data-file-index="${index}"]`);
  if (pill) {
    const statusSpan = pill.querySelector(".file-status");
    if (statusSpan) {
      if (status === "Done" && jobId && accessToken) {
        statusSpan.innerHTML = `<a href="/api/jobs/${jobId}/download/video?token=${encodeURIComponent(accessToken)}" class="file-download-link video">Download</a>`;
      } else {
        statusSpan.textContent = status;
      }
    }
  }
};

const handleVideoFiles = (files) => {
  if (!files || files.length === 0) return;
  selectedVideoFiles = [...files];
  renderVideoFiles(files);
};

const calculateVideoOverallProgress = () => {
  if (activeVideoJobs.length === 0) return 0;
  const totalProgress = activeVideoJobs.reduce((sum, job) => sum + (job.progress || 0), 0);
  return totalProgress / activeVideoJobs.length;
};

const updateVideoOverallStatus = () => {
  const completed = activeVideoJobs.filter((j) => j.status === "completed").length;
  const failed = activeVideoJobs.filter((j) => j.status === "failed").length;
  const cancelled = activeVideoJobs.filter((j) => j.status === "cancelled").length;
  const terminal = completed + failed + cancelled;
  const total = activeVideoJobs.length;

  const stopBtn = document.getElementById("stopVideoJobs");
  if (stopBtn) stopBtn.style.display = terminal < total && total > 0 ? "inline-block" : "none";

  if (terminal === total && total > 0) {
    setVideoStatus(`${completed} converted, ${failed} failed, ${cancelled} cancelled.`);
    setVideoResultMeta(`${completed} video(s) processed`, completed > 0 ? "Done" : "Cancelled");
  } else {
    const processing = total - terminal;
    setVideoStatus(`Converting ${processing} of ${total} video(s)...`);
    setVideoResultMeta(`${completed}/${total} completed`, "Running");
  }

  setVideoProgress(calculateVideoOverallProgress());
};

const pollVideoJob = (jobIndex, jobId, accessToken) => {
  streamJob(jobId, accessToken, (job) => {
    const progress =
      typeof job.progress === "number" ? Math.min(100, Math.max(0, job.progress)) : 0;
    const isTerminal = ["completed", "failed", "cancelled"].includes(job.status);
    activeVideoJobs[jobIndex].progress = isTerminal ? 100 : progress;
    activeVideoJobs[jobIndex].status = job.status;
    activeVideoJobs[jobIndex].result = job;
    if (job.status === "completed") {
      updateVideoFilePillStatus(jobIndex, "Done", jobId, accessToken);
    } else if (job.status === "failed") {
      updateVideoFilePillStatus(jobIndex, "Failed");
    } else if (job.status === "cancelled") {
      updateVideoFilePillStatus(jobIndex, "Cancelled");
    } else {
      updateVideoFilePillStatus(jobIndex, `${progress}%`);
    }
    updateVideoOverallStatus();
  });
};

const submitVideoFiles = async () => {
  if (!selectedVideoFiles.length) {
    setVideoStatus("Please choose video file(s) first.");
    return;
  }

  activeVideoJobs = [];
  setVideoProgress(0);
  setVideoStatus(`Uploading ${selectedVideoFiles.length} video(s)...`);
  setVideoResultMeta("Uploading...", "Starting");

  for (let i = 0; i < selectedVideoFiles.length; i++) {
    const file = selectedVideoFiles[i];
    const formData = new FormData(videoUploadForm);
    formData.set("file", file);
    formData.set("job_type", "video");

    updateVideoFilePillStatus(i, "Uploading...");

    try {
      const encKey = await encryptionKeyPromise;
      const response = await fetch("/api/jobs", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken, ...encKeyHeaders(encKey) },
        body: formData,
      });
      const payload = await response.json();

      if (!response.ok) {
        activeVideoJobs.push({
          jobId: null,
          fileIndex: i,
          filename: file.name,
          status: "failed",
          progress: 100,
          error: payload.error || "Upload failed",
        });
        updateVideoFilePillStatus(i, "Failed");
      } else {
        activeVideoJobs.push({
          jobId: payload.job_id,
          accessToken: payload.access_token,
          fileIndex: i,
          filename: file.name,
          status: "queued",
          progress: 0,
        });
        updateVideoFilePillStatus(i, "Queued");
        pollVideoJob(i, payload.job_id, payload.access_token);
      }
    } catch (err) {
      activeVideoJobs.push({
        jobId: null,
        fileIndex: i,
        filename: file.name,
        status: "failed",
        progress: 100,
        error: err.message,
      });
      updateVideoFilePillStatus(i, "Failed");
    }
  }

  updateVideoOverallStatus();
};

// ============================================
// Document Converter Tab Event Listeners
// ============================================
documentDropzone?.addEventListener("dragover", (event) => {
  event.preventDefault();
  documentDropzone.classList.add("is-dragging");
});

documentDropzone?.addEventListener("dragleave", () => {
  documentDropzone.classList.remove("is-dragging");
});

documentDropzone?.addEventListener("drop", (event) => {
  event.preventDefault();
  documentDropzone.classList.remove("is-dragging");
  handleDocumentFiles(event.dataTransfer.files);
});

documentFileInput?.addEventListener("change", (event) => {
  handleDocumentFiles(event.target.files);
  event.target.value = "";
});

documentUploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitDocumentFiles();
});

document.getElementById("stopDocumentJobs")?.addEventListener("click", async () => {
  await stopJobs(activeDocumentJobs, updateDocumentFilePillStatus);
  updateDocumentOverallStatus();
});

// ============================================
// Audio Converter Tab Event Listeners
// ============================================
audioDropzone?.addEventListener("dragover", (event) => {
  event.preventDefault();
  audioDropzone.classList.add("is-dragging");
});

audioDropzone?.addEventListener("dragleave", () => {
  audioDropzone.classList.remove("is-dragging");
});

audioDropzone?.addEventListener("drop", (event) => {
  event.preventDefault();
  audioDropzone.classList.remove("is-dragging");
  handleAudioFiles(event.dataTransfer.files);
});

audioFileInput?.addEventListener("change", (event) => {
  handleAudioFiles(event.target.files);
  event.target.value = "";
});

audioUploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitAudioFiles();
});

document.getElementById("stopAudioJobs")?.addEventListener("click", async () => {
  await stopJobs(activeAudioJobs, updateAudioFilePillStatus);
  updateAudioOverallStatus();
});

// ============================================
// Video Converter Tab Event Listeners
// ============================================
videoDropzone?.addEventListener("dragover", (event) => {
  event.preventDefault();
  videoDropzone.classList.add("is-dragging");
});

videoDropzone?.addEventListener("dragleave", () => {
  videoDropzone.classList.remove("is-dragging");
});

videoDropzone?.addEventListener("drop", (event) => {
  event.preventDefault();
  videoDropzone.classList.remove("is-dragging");
  handleVideoFiles(event.dataTransfer.files);
});

videoFileInput?.addEventListener("change", (event) => {
  handleVideoFiles(event.target.files);
  event.target.value = "";
});

videoUploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitVideoFiles();
});

document.getElementById("stopVideoJobs")?.addEventListener("click", async () => {
  await stopJobs(activeVideoJobs, updateVideoFilePillStatus);
  updateVideoOverallStatus();
});

// ============================================
// PDF Tools Tab Elements & State
// ============================================
const pdfDropzone = document.getElementById("pdfDropzone");
const pdfFileInput = document.getElementById("pdfFileInput");
const pdfFileList = document.getElementById("pdfFileList");
const pdfUploadForm = document.getElementById("pdfUploadForm");
const pdfStatusMessage = document.getElementById("pdfStatusMessage");
const pdfResultFilename = document.getElementById("pdfResultFilename");
const pdfResultStatus = document.getElementById("pdfResultStatus");
const pdfProgressFill = document.getElementById("pdfProgressFill");
const pdfProgressPercent = document.getElementById("pdfProgressPercent");
const pdfPreviewArea = document.getElementById("pdfPreviewArea");
const pdfModeInput = document.getElementById("pdfModeInput");
const pdfDropzoneHint = document.getElementById("pdfDropzoneHint");
const pdfToolGrid = document.getElementById("pdfToolGrid");

let selectedPdfFiles = [];
let currentPdfTool = "merge";

// Tool configuration: hints, accept types, multi-file, options panel
const pdfToolConfig = {
  merge:        { hint: "Upload 2 or more PDF files to merge (Max 25MB each)", accept: ".pdf", multi: true, opts: null },
  split:        { hint: "Upload a PDF file to split into individual pages", accept: ".pdf", multi: false, opts: null },
  compress:     { hint: "Upload a PDF file to compress and reduce file size", accept: ".pdf", multi: false, opts: null },
  rotate:       { hint: "Upload a PDF file to rotate all pages", accept: ".pdf", multi: false, opts: "opts-rotate" },
  extract:      { hint: "Upload a PDF and specify page numbers to extract", accept: ".pdf", multi: false, opts: "opts-pages" },
  delete:       { hint: "Upload a PDF and specify page numbers to remove", accept: ".pdf", multi: false, opts: "opts-pages" },
  watermark:    { hint: "Upload a PDF to add a text watermark overlay", accept: ".pdf", multi: false, opts: "opts-watermark" },
  page_numbers: { hint: "Upload a PDF to add page numbers", accept: ".pdf", multi: false, opts: "opts-page-numbers" },
  protect:      { hint: "Upload a PDF to encrypt with a password", accept: ".pdf", multi: false, opts: "opts-password" },
  unlock:       { hint: "Upload a password-protected PDF to decrypt", accept: ".pdf", multi: false, opts: "opts-password" },
  to_images:    { hint: "Upload a PDF to convert each page to an image", accept: ".pdf", multi: false, opts: "opts-to-images" },
  from_images:  { hint: "Upload images to combine into a single PDF (PNG, JPG, etc.)", accept: ".png,.jpg,.jpeg,.gif,.bmp,.tif,.tiff,.webp", multi: true, opts: null },
  metadata:     { hint: "Upload a PDF to edit its metadata (title, author, etc.)", accept: ".pdf", multi: false, opts: "opts-metadata" },
};

const selectPdfTool = (tool) => {
  currentPdfTool = tool;
  const config = pdfToolConfig[tool];
  if (!config) return;

  // Update active button
  pdfToolGrid?.querySelectorAll(".pdf-tool-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tool === tool);
  });

  // Sync mobile select
  const _pdfMobSel = document.getElementById("pdfToolMobileSelect");
  if (_pdfMobSel && _pdfMobSel.value !== tool) _pdfMobSel.value = tool;

  // Update hidden mode input
  if (pdfModeInput) pdfModeInput.value = tool;

  // Update dropzone hint and accept type
  if (pdfDropzoneHint) pdfDropzoneHint.textContent = config.hint;
  if (pdfFileInput) {
    pdfFileInput.accept = config.accept;
    pdfFileInput.multiple = config.multi;
  }

  // Show/hide option panels
  document.querySelectorAll(".pdf-tool-options").forEach((el) => {
    el.style.display = "none";
  });
  if (config.opts) {
    const optsEl = document.getElementById(config.opts);
    if (optsEl) optsEl.style.display = "";
  }

  // Update password label
  if (tool === "protect") {
    const label = document.getElementById("passwordLabel");
    if (label) label.textContent = "Set Password";
  } else if (tool === "unlock") {
    const label = document.getElementById("passwordLabel");
    if (label) label.textContent = "Enter Password";
  }

  // Clear selected files on tool change
  selectedPdfFiles = [];
  if (pdfFileList) pdfFileList.innerHTML = "";
  setPdfStatus("Ready to process.");
  setPdfResultMeta("Awaiting upload", "Idle");
  setPdfProgress(0);
  if (pdfPreviewArea) pdfPreviewArea.innerHTML = "<p>Processed PDF will be available for download.</p>";
};

// Attach tool selector event listeners
pdfToolGrid?.querySelectorAll(".pdf-tool-btn").forEach((btn) => {
  btn.addEventListener("click", () => selectPdfTool(btn.dataset.tool));
});

// Mobile PDF tool select
document.getElementById("pdfToolMobileSelect")?.addEventListener("change", (e) => {
  selectPdfTool(e.target.value);
});

const setPdfStatus = (message) => {
  if (pdfStatusMessage) pdfStatusMessage.textContent = message;
};

const setPdfResultMeta = (name, status) => {
  if (pdfResultFilename) pdfResultFilename.textContent = name;
  if (pdfResultStatus) pdfResultStatus.textContent = status;
};

const setPdfProgress = (value) => {
  const safeValue = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  if (pdfProgressFill) pdfProgressFill.style.width = `${safeValue}%`;
  if (pdfProgressPercent) pdfProgressPercent.textContent = `${Math.round(safeValue)}%`;
};

const renderPdfFiles = (files) => {
  if (!pdfFileList) return;
  pdfFileList.innerHTML = "";
  [...files].forEach((file, index) => {
    const pill = document.createElement("div");
    pill.className = "file-pill";
    pill.dataset.fileIndex = index;
    const nameSpan = document.createElement("span");
    nameSpan.textContent = file.name;
    const sizeSpan = document.createElement("span");
    sizeSpan.className = "file-status";
    sizeSpan.textContent = `${Math.ceil(file.size / 1024)} KB`;
    pill.appendChild(nameSpan);
    pill.appendChild(sizeSpan);
    pdfFileList.appendChild(pill);
  });
};

const handlePdfFiles = (files) => {
  if (!files || files.length === 0) return;
  selectedPdfFiles = [...files];
  renderPdfFiles(files);
};

const pollPdfJob = (jobId, accessToken) => {
  streamJob(jobId, accessToken, (job) => {
    const progress =
      typeof job.progress === "number" ? Math.min(100, Math.max(0, job.progress)) : 0;
    setPdfProgress(progress);
    if (job.status === "completed") {
      setPdfStatus("Processing complete!");
      setPdfResultMeta("Done", "Completed");
      setPdfProgress(100);
      if (pdfPreviewArea) {
        pdfPreviewArea.innerHTML = `<a href="/api/jobs/${jobId}/download/pdf?token=${encodeURIComponent(accessToken)}" class="primary btn" style="display:inline-block;margin-top:10px;">Download Result</a>`;
      }
    } else if (job.status === "failed") {
      setPdfStatus(`Failed: ${job.error || "unknown error"}`);
      setPdfResultMeta("Failed", "Error");
      setPdfProgress(100);
    } else {
      setPdfStatus(`Processing... ${progress}%`);
    }
  });
};

const submitPdfFiles = async () => {
  if (!selectedPdfFiles.length) {
    setPdfStatus("Please choose file(s) first.");
    return;
  }

  const pdfMode = currentPdfTool;

  if (pdfMode === "merge" && selectedPdfFiles.length < 2) {
    setPdfStatus("Please select at least 2 PDFs to merge.");
    return;
  }

  setPdfProgress(0);
  setPdfStatus("Uploading...");
  setPdfResultMeta("Uploading...", "Starting");
  if (pdfPreviewArea) pdfPreviewArea.innerHTML = "<p>Processing...</p>";

  const formData = new FormData();
  for (const file of selectedPdfFiles) {
    formData.append("files", file);
  }
  formData.set("pdf_mode", pdfMode);

  // Append tool-specific options from the form
  if (pdfMode === "rotate") {
    const deg = pdfUploadForm?.querySelector("input[name='rotate_degrees']:checked")?.value || "90";
    formData.set("rotate_degrees", deg);
  } else if (pdfMode === "extract" || pdfMode === "delete") {
    formData.set("page_range", pdfUploadForm?.querySelector("input[name='page_range']")?.value || "1");
  } else if (pdfMode === "watermark") {
    formData.set("watermark_text", pdfUploadForm?.querySelector("input[name='watermark_text']")?.value || "WATERMARK");
    formData.set("watermark_opacity", pdfUploadForm?.querySelector("input[name='watermark_opacity']")?.value || "0.3");
    formData.set("watermark_font_size", pdfUploadForm?.querySelector("input[name='watermark_font_size']")?.value || "60");
    formData.set("watermark_rotation", pdfUploadForm?.querySelector("input[name='watermark_rotation']")?.value || "45");
  } else if (pdfMode === "protect" || pdfMode === "unlock") {
    formData.set("password", pdfUploadForm?.querySelector("input[name='password']")?.value || "");
  } else if (pdfMode === "to_images") {
    formData.set("image_format", pdfUploadForm?.querySelector("select[name='image_format']")?.value || "png");
    formData.set("dpi", pdfUploadForm?.querySelector("select[name='dpi']")?.value || "200");
  } else if (pdfMode === "page_numbers") {
    formData.set("number_position", pdfUploadForm?.querySelector("select[name='number_position']")?.value || "bottom-center");
    formData.set("start_number", pdfUploadForm?.querySelector("input[name='start_number']")?.value || "1");
  } else if (pdfMode === "metadata") {
    formData.set("meta_title", pdfUploadForm?.querySelector("input[name='meta_title']")?.value || "");
    formData.set("meta_author", pdfUploadForm?.querySelector("input[name='meta_author']")?.value || "");
    formData.set("meta_subject", pdfUploadForm?.querySelector("input[name='meta_subject']")?.value || "");
    formData.set("meta_keywords", pdfUploadForm?.querySelector("input[name='meta_keywords']")?.value || "");
  }

  try {
    const encKey = await encryptionKeyPromise;
    const response = await fetch("/api/pdf-jobs", {
      method: "POST",
      headers: { "X-CSRFToken": csrfToken, ...encKeyHeaders(encKey) },
      body: formData,
    });
    const payload = await response.json();

    if (!response.ok) {
      setPdfStatus(`Error: ${payload.error || "Upload failed"}`);
      setPdfResultMeta("Failed", "Error");
      return;
    }

    setPdfStatus("Processing...");
    setPdfResultMeta("Processing...", "Running");
    pollPdfJob(payload.job_id, payload.access_token);
  } catch (err) {
    setPdfStatus(`Error: ${err.message}`);
    setPdfResultMeta("Failed", "Error");
  }
};

pdfDropzone?.addEventListener("dragover", (event) => {
  event.preventDefault();
  pdfDropzone.classList.add("is-dragging");
});

pdfDropzone?.addEventListener("dragleave", () => {
  pdfDropzone.classList.remove("is-dragging");
});

pdfDropzone?.addEventListener("drop", (event) => {
  event.preventDefault();
  pdfDropzone.classList.remove("is-dragging");
  handlePdfFiles(event.dataTransfer.files);
});

pdfFileInput?.addEventListener("change", (event) => {
  handlePdfFiles(event.target.files);
  event.target.value = "";
});

pdfUploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitPdfFiles();
});

// ============================================
// Translate Tab Elements & State
// ============================================
const translateForm = document.getElementById("translateForm");
const translateDropzone = document.getElementById("translateDropzone");
const translateFileInput = document.getElementById("translateFileInput");
const translateFileList = document.getElementById("translateFileList");
const translateStatusMessage = document.getElementById("translateStatusMessage");
const translateResultFilename = document.getElementById("translateResultFilename");
const translateResultStatus = document.getElementById("translateResultStatus");
const translateProgressFill = document.getElementById("translateProgressFill");
const translateProgressPercent = document.getElementById("translateProgressPercent");
const translateResultText = document.getElementById("translateResultText");
const downloadTranslated = document.getElementById("downloadTranslated");
const downloadTranslateJson = document.getElementById("downloadTranslateJson");
const copyTranslated = document.getElementById("copyTranslated");
const translateDropzoneWrap = document.getElementById("translateDropzoneWrap");
const translateTextareaWrap = document.getElementById("translateTextareaWrap");
const translateSourceText = document.getElementById("translateSourceText");

let selectedTranslateFile = null;

// ============================================
// Translate Tab Functions
// ============================================
const setTranslateStatus = (message) => {
  if (translateStatusMessage) translateStatusMessage.textContent = message;
};

const setTranslateResultMeta = (name, status) => {
  if (translateResultFilename) translateResultFilename.textContent = name;
  if (translateResultStatus) translateResultStatus.textContent = status;
};

const setTranslateProgress = (value) => {
  const safeValue = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  if (translateProgressFill) translateProgressFill.style.width = `${safeValue}%`;
  if (translateProgressPercent) translateProgressPercent.textContent = `${Math.round(safeValue)}%`;
};

const setTranslateActions = (jobId, accessToken, ready) => {
  if (downloadTranslated) {
    downloadTranslated.href = ready ? `/api/jobs/${jobId}/download/translated?token=${encodeURIComponent(accessToken)}` : "#";
    downloadTranslated.setAttribute("aria-disabled", ready ? "false" : "true");
    downloadTranslated.dataset.filename = ready ? `translated.txt` : "";
  }
  if (downloadTranslateJson) {
    downloadTranslateJson.href = ready ? `/api/jobs/${jobId}/download/json?token=${encodeURIComponent(accessToken)}` : "#";
    downloadTranslateJson.setAttribute("aria-disabled", ready ? "false" : "true");
    downloadTranslateJson.dataset.filename = ready ? `translate_result.json` : "";
  }
  if (copyTranslated) {
    copyTranslated.disabled = !ready;
    copyTranslated.setAttribute("aria-disabled", ready ? "false" : "true");
  }
};

const pollTranslateJob = (jobId, accessToken) => {
  streamJob(jobId, accessToken, async (job) => {
    const progress = typeof job.progress === "number" ? Math.min(100, Math.max(0, job.progress)) : 0;
    setTranslateProgress(progress);

    if (job.status === "completed") {
      setTranslateStatus("Translation complete!");
      setTranslateResultMeta("Done", "Completed");
      setTranslateProgress(100);
      setTranslateActions(jobId, accessToken, true);
      // Fetch and display the translated text
      try {
        const ek = await encryptionKeyPromise;
        const resp = await fetch(`/api/jobs/${jobId}/result?token=${encodeURIComponent(accessToken)}`, {
          headers: encKeyHeaders(ek),
        });
        const result = await resp.json();
        if (translateResultText) {
          translateResultText.value = result.final_text || "Translation complete. Download the file to view.";
        }
      } catch {
        if (translateResultText) translateResultText.value = "Translation complete. Download the file to view.";
      }
    } else if (job.status === "failed") {
      setTranslateStatus(`Failed: ${job.error || "unknown error"}`);
      setTranslateResultMeta("Failed", "Error");
      setTranslateProgress(100);
    } else {
      setTranslateStatus(`Translating... ${progress}%`);
      setTranslateResultMeta("Processing...", "Running");
    }
  });
};

const submitTranslate = async () => {
  const inputMethod = translateForm?.querySelector("input[name='translate_input_method']:checked")?.value || "file";
  const pastedText = translateSourceText?.value?.trim() || "";

  if (inputMethod === "file" && !selectedTranslateFile) {
    setTranslateStatus("Please choose a file first.");
    return;
  }
  if (inputMethod === "text" && !pastedText) {
    setTranslateStatus("Please paste some text first.");
    return;
  }

  setTranslateProgress(0);
  setTranslateStatus("Uploading...");
  setTranslateResultMeta("Uploading...", "Starting");
  setTranslateActions(null, null, false);
  if (translateResultText) translateResultText.value = "";

  const formData = new FormData();
  formData.set("job_type", "translate");
  formData.set("source_lang", document.getElementById("translateSourceLang")?.value || "auto");
  formData.set("target_lang", document.getElementById("translateTargetLang")?.value || "en");
  formData.set("engine", translateForm?.querySelector("input[name='engine']:checked")?.value || "argos");

  if (inputMethod === "file" && selectedTranslateFile) {
    formData.set("file", selectedTranslateFile);
  } else {
    formData.set("text", pastedText);
  }

  try {
    const encKey = await encryptionKeyPromise;
    const response = await fetch("/api/jobs", {
      method: "POST",
      headers: { "X-CSRFToken": csrfToken, ...encKeyHeaders(encKey) },
      body: formData,
    });
    const payload = await response.json();

    if (!response.ok) {
      setTranslateStatus(`Error: ${payload.error || "Upload failed"}`);
      setTranslateResultMeta("Failed", "Error");
      return;
    }

    const name = inputMethod === "file" ? (selectedTranslateFile?.name || "input") : "pasted text";
    setTranslateStatus("Processing...");
    setTranslateResultMeta(name, "Running");
    pollTranslateJob(payload.job_id, payload.access_token);
  } catch (err) {
    setTranslateStatus(`Error: ${err.message}`);
    setTranslateResultMeta("Failed", "Error");
  }
};

// ============================================
// Translate Tab Event Listeners
// ============================================

// Input method toggle: show/hide dropzone vs textarea
translateForm?.querySelectorAll("input[name='translate_input_method']").forEach((radio) => {
  radio.addEventListener("change", () => {
    const isFile = radio.value === "file";
    if (translateDropzoneWrap) translateDropzoneWrap.style.display = isFile ? "" : "none";
    if (translateTextareaWrap) translateTextareaWrap.style.display = isFile ? "none" : "";
  });
});

translateDropzone?.addEventListener("dragover", (event) => {
  event.preventDefault();
  translateDropzone.classList.add("is-dragging");
});

translateDropzone?.addEventListener("dragleave", () => {
  translateDropzone.classList.remove("is-dragging");
});

translateDropzone?.addEventListener("drop", (event) => {
  event.preventDefault();
  translateDropzone.classList.remove("is-dragging");
  const files = event.dataTransfer.files;
  if (files && files.length > 0) {
    selectedTranslateFile = files[0];
    if (translateFileList) {
      translateFileList.innerHTML = `<div class="file-pill"><span>${selectedTranslateFile.name}</span><span class="file-status">${Math.ceil(selectedTranslateFile.size / 1024)} KB</span></div>`;
    }
  }
});

translateFileInput?.addEventListener("change", (event) => {
  if (event.target.files && event.target.files.length > 0) {
    selectedTranslateFile = event.target.files[0];
    if (translateFileList) {
      translateFileList.innerHTML = `<div class="file-pill"><span>${selectedTranslateFile.name}</span><span class="file-status">${Math.ceil(selectedTranslateFile.size / 1024)} KB</span></div>`;
    }
  }
  event.target.value = "";
});

translateForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await submitTranslate();
});

copyTranslated?.addEventListener("click", async () => {
  if (!translateResultText?.value) return;
  await navigator.clipboard.writeText(translateResultText.value);
  setTranslateStatus("Copied translated text.");
});

// ============================================
// Dark Mode Toggle
// ============================================
const themeToggle = document.getElementById("themeToggle");

themeToggle?.addEventListener("click", () => {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  const next = isDark ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  localStorage.setItem("theme", next);
});

// ============================================
// Mobile Menu Toggle
// ============================================
const mobileMenuToggle = document.querySelector(".mobile-menu-toggle");
const mainNav = document.querySelector(".main-nav");

mobileMenuToggle?.addEventListener("click", () => {
  mobileMenuToggle.classList.toggle("active");
  mainNav?.classList.toggle("active");
});

// Close mobile menu when clicking on a link
mainNav?.querySelectorAll(".nav-link").forEach((link) => {
  link.addEventListener("click", () => {
    mobileMenuToggle?.classList.remove("active");
    mainNav?.classList.remove("active");
  });
});

// Close mobile menu when clicking outside
document.addEventListener("click", (event) => {
  if (
    mainNav?.classList.contains("active") &&
    !mainNav.contains(event.target) &&
    !mobileMenuToggle?.contains(event.target)
  ) {
    mobileMenuToggle?.classList.remove("active");
    mainNav?.classList.remove("active");
  }
});

// ============================================
// Mobile pill-row → select auto-generation
// ============================================
// For every .pill-row containing radio inputs, auto-create a .pill-row-mobile-select
// that is shown on mobile and hidden on desktop (see CSS). The select and radios
// stay in sync bidirectionally.
document.querySelectorAll(".pill-row").forEach((pillRow) => {
  const radios = Array.from(pillRow.querySelectorAll("input[type='radio']"));
  if (radios.length === 0) return;

  const sel = document.createElement("select");
  sel.className = "pill-row-mobile-select";
  const labelEl = pillRow.closest(".field-group")?.querySelector(".group-label");
  sel.setAttribute("aria-label", labelEl?.textContent?.trim() || radios[0].name);

  radios.forEach((radio) => {
    const opt = document.createElement("option");
    opt.value = radio.value;
    // Use the pill label text, stripping the hidden radio input text
    const pillLabel = radio.closest(".pill");
    opt.textContent = pillLabel
      ? pillLabel.textContent.trim()
      : radio.value;
    if (radio.checked) opt.selected = true;
    sel.appendChild(opt);
  });

  // select → radio
  sel.addEventListener("change", () => {
    const radio = pillRow.querySelector(`input[type='radio'][value="${sel.value}"]`);
    if (radio) {
      radio.checked = true;
      radio.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });

  // radio → select (keep in sync when desktop radio is clicked)
  radios.forEach((radio) => {
    radio.addEventListener("change", () => {
      if (radio.checked && sel.value !== radio.value) sel.value = radio.value;
    });
  });

  pillRow.parentNode.insertBefore(sel, pillRow);
});

// ============================================
// Initialization
// ============================================
setActionState(getSelectedMode(), null, false);
setProgress(0);
setImageProgress(0);
setDocumentProgress(0);
setAudioProgress(0);
setVideoProgress(0);
setPdfProgress(0);
