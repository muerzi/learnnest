document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});

const editor = document.querySelector("form[data-editor]");
if (editor) {
  const hidden = editor.elements.draft;
  const setPath = (object, path, value) => {
    const keys = path.split(".");
    const last = keys.pop();
    const target = keys.reduce((part, key) => part[key], object);
    target[last] = value;
  };
  let edited = false;
  editor.addEventListener("input", () => { edited = true; });
  editor.addEventListener("invalid", (event) => {
    const details = event.target.closest("details");
    if (details) details.open = true;
  }, true);
  editor.addEventListener("submit", () => {
    const packageData = JSON.parse(hidden.value);
    editor.querySelectorAll("[data-path]").forEach((field) => {
      const value = field.hasAttribute("data-number") ? Number(field.value) : field.value.trim();
      setPath(packageData, field.dataset.path, value);
    });
    editor.querySelectorAll("[data-topic-path]").forEach((field) => {
      setPath(packageData, field.dataset.topicPath, packageData.topics[Number(field.value)].title);
    });
    hidden.value = JSON.stringify(packageData);
  });
  document.querySelector("form[data-publish]")?.addEventListener("submit", (event) => {
    if (edited && !window.confirm("Es gibt ungespeicherte Änderungen. Gespeicherten Entwurf veröffentlichen?")) {
      event.preventDefault();
    }
  });
}

const job = document.querySelector("[data-job]");
if (job) {
  const refresh = async () => {
    try {
      const response = await fetch(job.dataset.job);
      if (response.ok) {
        const {status} = await response.json();
        if (status === "done" || status === "failed") {
          window.location.reload();
          return;
        }
        job.textContent = status === "running" ? "Wird verarbeitet" : "In Warteschlange";
      }
    } catch {
      // The refresh link remains available when the connection drops.
    }
    window.setTimeout(refresh, 2000);
  };
  window.setTimeout(refresh, 1000);
}

const quiz = document.querySelector("form[data-quiz]");
if (quiz) {
  const progress = quiz.querySelector("progress");
  const output = quiz.querySelector("output");
  const update = () => {
    progress.value = quiz.querySelectorAll("input[type=radio]:checked").length;
    output.value = `${progress.value} von ${progress.max}`;
  };
  quiz.addEventListener("change", update);
  window.addEventListener("pageshow", update);
  update();
}
