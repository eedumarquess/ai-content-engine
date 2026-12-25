// Tela única, sem build. O endereço (#id ou #novo) decide o que aparece à direita.
// Todo texto vindo da API entra como texto, nunca como HTML.

const PRESET_ID = "c7d7f8a1-5e54-4fb3-9a9a-0c0a9fd0f7d1";
const PLATFORMS = { linkedin: "LinkedIn", instagram: "Instagram", x: "X" };
const FORMATS = { thread: "Thread", post: "Post", carrossel: "Carrossel" };
const STEPS = { content: ["Escrita", "Escrevendo"], review: ["Revisão", "Revisando"] };
const STATUS = {
  queued: ["s-run", "Na fila"],
  running: ["s-run", "Gerando"],
  completed: ["s-ok", "Pronto"],
  failed: ["s-bad", "Falhou"],
};
const DOCUMENTS = { persona: "Persona", knowledge: "Referência", performance: "Desempenho" };

const main = document.getElementById("main");
const historyList = document.getElementById("history");
const moreButton = document.getElementById("more");
const alertBox = document.getElementById("alert");

let items = [];
let current = null; // { id, data, details } da geração aberta
let prefill = null; // pedido a repetir no formulário
let tab = "post";
let version = "final";
let offline = false;

// ---------- utilidades

function h(tag, props = {}, ...children) {
  const element = Object.assign(document.createElement(tag), props);
  element.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return element;
}

const isPending = (status) => status === "queued" || status === "running";
const plural = (count, one, many) => `${count.toLocaleString("pt-BR")} ${count === 1 ? one : many}`;
const percent = (rate) =>
  (rate * 100).toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "%";

function when(iso) {
  const date = new Date(iso);
  const time = date.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return `hoje, ${time}`;
  if (date.toDateString() === yesterday.toDateString()) return `ontem, ${time}`;
  return `${date.toLocaleDateString("pt-BR")}, ${time}`;
}

function duration(ms, decimals) {
  const seconds = Math.max(ms, 0) / 1000;
  if (seconds < 60) {
    const digits = decimals ? 1 : 0;
    const value = decimals ? seconds : Math.floor(seconds);
    return `${value.toLocaleString("pt-BR", { minimumFractionDigits: digits, maximumFractionDigits: digits })} s`;
  }
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 60)} min ${String(whole % 60).padStart(2, "0")} s`;
}

class ApiError extends Error {
  constructor(status, errors) {
    super(errors[0]?.message ?? `HTTP ${status}`);
    this.status = status;
    this.code = errors[0]?.code;
  }
}

async function request(method, path, body) {
  let response;
  try {
    // Com o endereço completo funciona mesmo se a página foi aberta com usuario:senha@.
    response = await fetch(location.origin + path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body && JSON.stringify(body),
    });
  } catch {
    setOffline(true);
    throw new ApiError(0, [{ message: "A aplicação não está respondendo." }]);
  }
  if (response.status === 204) return null;
  const payload = await response.json().catch(() => ({}));
  // O /health/ready responde 503 com o mesmo formato quando algo está fora do ar.
  if (!response.ok && !payload.dependencies) throw new ApiError(response.status, payload.errors ?? []);
  return payload;
}

// ---------- situação dos serviços

function setOffline(value) {
  if (value && !offline) {
    showHealth([["Aplicação", false, "desligada"]]);
    showAlert("A aplicação não está respondendo.", "Se ela não estiver reiniciando, abra o iniciar.cmd.");
  }
  offline = value;
}

function showAlert(title, text) {
  alertBox.hidden = !title;
  // Trocar só quando muda evita que o leitor de tela repita o aviso.
  if (title && alertBox.textContent !== `${title} ${text}`) {
    alertBox.replaceChildren(h("b", {}, title), ` ${text}`);
  }
}

function showHealth(services) {
  document.getElementById("health").replaceChildren(
    ...services.map(([name, ok, text]) =>
      h("span", {}, `${name} `, h("b", { className: ok === null ? "" : ok ? "s-ok" : "s-bad" }, text)),
    ),
  );
}

async function checkHealth() {
  let dependencies;
  try {
    ({ dependencies } = await request("GET", "/health/ready"));
  } catch {
    return;
  }
  setOffline(false);
  const database = dependencies.postgres === "ok";
  const ollama = dependencies.ollama === "ok";
  const names = Object.keys(dependencies.models);
  const missing = names.filter((name) => !dependencies.models[name]);

  // A API para na primeira falha: sem o banco, ela nem chega a olhar o Ollama.
  const unknown = "sem informação";
  showHealth([
    ["Banco", database, database ? "no ar" : "fora do ar"],
    ["Ollama", database ? ollama : null, !database ? unknown : ollama ? "no ar" : "fechado"],
    [
      "Modelos",
      ollama ? !missing.length : null,
      ollama ? `${names.length - missing.length} de ${names.length}` : unknown,
    ],
  ]);

  if (!database) showAlert("O banco está fora do ar.", "Abra o iniciar.cmd para subir de novo.");
  else if (!ollama)
    showAlert("O Ollama está fechado.", "Abra o Ollama pelo menu Iniciar. Enquanto isso, novos posts vão falhar.");
  else if (missing.length)
    showAlert(`Falta baixar: ${missing.join(", ")}.`, "Abra o iniciar.cmd para baixar.");
  else showAlert(null);
}

// ---------- histórico

function showHistory() {
  const focused = document.activeElement?.closest?.("#history a")?.hash;
  historyList.replaceChildren(
    ...items.map((item) => {
      const [color, label] = STATUS[item.status];
      const link = h(
        "a",
        { href: `#${item.generation_id}` },
        h("span", { className: "topic" }, item.topic),
        h(
          "span",
          { className: "when" },
          h("span", { className: color }, label),
          ` · ${when(item.created_at)}`,
        ),
      );
      if (link.hash === location.hash) link.setAttribute("aria-current", "true");
      return h("li", {}, link);
    }),
  );
  if (!items.length) {
    historyList.append(h("li", { className: "soft empty" }, "Seus posts aparecem aqui."));
  }
  if (focused) historyList.querySelector(`a[href="${focused}"]`)?.focus();
}

async function loadHistory() {
  const page = await request("GET", "/generations");
  // Mantém as páginas antigas já abertas, atrás da primeira, que é a que muda.
  const fresh = new Set(page.generations.map((item) => item.generation_id));
  const older = page.has_more ? items.filter((item) => !fresh.has(item.generation_id)) : [];
  const next = [...page.generations, ...older];
  if (JSON.stringify(next) !== JSON.stringify(items) || !items.length) {
    items = next;
    showHistory();
  }
  if (!older.length) moreButton.hidden = !page.has_more;
}

moreButton.addEventListener("click", async () => {
  moreButton.disabled = true;
  try {
    const page = await request("GET", `/generations?offset=${items.length}`);
    const known = new Set(items.map((item) => item.generation_id));
    items = [...items, ...page.generations.filter((item) => !known.has(item.generation_id))];
    moreButton.hidden = !page.has_more;
    showHistory();
  } catch {
    // O aviso de aplicação desligada já aparece no topo.
  }
  moreButton.disabled = false;
});

// ---------- novo post

function select(id, options, value) {
  const all = value && !(value in options) ? { ...options, [value]: value } : options;
  const element = h("select", { id }, Object.entries(all).map(([key, text]) => h("option", { value: key }, text)));
  if (value) element.value = value;
  return element;
}

function showForm() {
  current = null;
  const start = prefill ?? {};
  prefill = null;

  const topic = h("textarea", {
    id: "topic",
    required: true,
    placeholder: "Ex.: Como reduzir alucinação em um sistema de RAG",
    value: start.topic ?? "",
  });
  const platform = select("platform", PLATFORMS, start.platform);
  const format = select("format", FORMATS, start.format);
  const button = h("button", { className: "primary" }, "Gerar post");
  const note = h("span", { className: "soft" }, "Leva de 30 segundos a alguns minutos.");

  const form = h(
    "form",
    { className: "form" },
    h("div", {}, h("label", { htmlFor: "topic" }, "Tema"), topic),
    h(
      "div",
      { className: "pair" },
      h("div", {}, h("label", { htmlFor: "platform" }, "Plataforma"), platform),
      h("div", {}, h("label", { htmlFor: "format" }, "Formato"), format),
    ),
    h("div", { className: "row" }, button, note),
  );
  topic.addEventListener("input", () => topic.setCustomValidity(""));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!topic.value.trim()) {
      topic.setCustomValidity("Escreva o tema do post.");
      topic.reportValidity();
      return;
    }
    button.disabled = true;
    try {
      await generate({ topic: topic.value, platform: platform.value, format: format.value });
    } catch (error) {
      button.disabled = false;
      note.className = "s-bad";
      note.textContent = `Não foi possível gerar o post. ${error.message}`;
    }
  });
  main.replaceChildren(h("h1", {}, "Novo post"), form);
  topic.focus();
}

async function generate({ topic, platform, format }) {
  const ack = await request("POST", "/generate-content", {
    topic,
    platform,
    format,
    pipeline_preset_id: PRESET_ID,
  });
  location.hash = ack.generation_id;
  await loadHistory();
}

// ---------- geração aberta

async function openGeneration(id) {
  let data, details;
  try {
    // Nesta ordem, os detalhes nunca são mais velhos que o status.
    data = await request("GET", `/generations/${id}`);
    details = await request("GET", `/generations/${id}/details`);
  } catch (error) {
    if (location.hash !== `#${id}` || error.status === 0) return;
    current = null;
    main.replaceChildren(
      h("h1", {}, error.status === 404 ? "Este post não existe mais" : "Não foi possível abrir este post"),
      h("p", { className: "soft" }, error.status === 404 ? "Escolha outro no histórico." : error.message),
    );
    return;
  }
  if (location.hash !== `#${id}`) return; // o usuário já abriu outra coisa

  const wasPending = current?.id === id && isPending(current.data.status);
  current = { id, data, details };
  if (wasPending && isPending(data.status)) showTrack();
  else showGeneration();
}

function showGeneration() {
  const { data, details } = current;
  const parts = [
    h("h1", {}, details.topic),
    h(
      "p",
      { className: "soft" },
      [
        PLATFORMS[details.platform] ?? details.platform,
        FORMATS[details.format] ?? details.format,
        when(data.metadata.created_at),
      ].join(" · "),
    ),
    h("div", { className: "track", id: "track" }),
  ];
  if (isPending(data.status)) {
    parts.push(
      h(
        "p",
        { className: "soft" },
        "Você pode fechar esta página ou pedir outro post. A geração continua e aparece no histórico quando terminar.",
      ),
    );
  } else if (data.status === "failed") {
    parts.push(failure(), actions(false));
    if (details.calls.length) {
      parts.push(h("section", { className: "calls" }, h("h2", {}, "Chamadas ao modelo"), calls()));
    }
  } else {
    parts.push(tabs(), h("div", { id: "panel" }));
  }
  main.replaceChildren(...parts);
  showTrack();
  if (data.status === "completed") showPanel();
}

function showTrack() {
  const track = document.getElementById("track");
  if (!track || !current) return;
  const { data, details } = current;
  track.replaceChildren(
    ...data.metadata.steps.map((step, index) => {
      const [name, doing] = STEPS[step.name];
      const timing = details.steps.find((item) => item.name === step.name) ?? {};
      const attempt = `${step.attempt_count}ª tentativa`;
      const pending = isPending(data.status);
      const started = timing.started_at && new Date(timing.started_at);
      let color = "soft";
      let note = pending ? (index ? "Espera a escrita" : "Na fila") : "Não começou";
      let time = "";
      let live = false;

      if (step.status === "completed") {
        color = "s-ok";
        note = `Pronta na ${attempt}`;
        time = duration(new Date(timing.finished_at) - started, true);
      } else if (step.status === "dlq") {
        color = "s-bad";
        note = `Falhou depois de ${plural(step.attempt_count, "tentativa", "tentativas")}`;
      } else if (step.attempt_count > 0 && pending) {
        color = "s-run";
        note = `${doing}, ${attempt}`;
        time = duration(Date.now() - started, false);
        live = true;
      }
      return h(
        "div",
        { className: live ? "step live" : "step" },
        h("b", {}, name),
        h("time", {}, time),
        h("small", { className: color }, note),
      );
    }),
  );
}

const PANELS = { post: ["Post", postPanel], performance: ["Desempenho", performancePanel], inside: ["Por dentro", calls] };

function toggles(className, options, selected, choose) {
  const buttons = Object.entries(options).map(([key, text]) => {
    const button = h("button", { type: "button" }, text);
    button.setAttribute("aria-pressed", key === selected);
    button.addEventListener("click", () => {
      buttons.forEach((other) => other.setAttribute("aria-pressed", other === button));
      choose(key);
    });
    return button;
  });
  return h("div", { className }, buttons);
}

function tabs() {
  const names = Object.fromEntries(Object.entries(PANELS).map(([key, [name]]) => [key, name]));
  return toggles("tabs", names, tab, (key) => {
    tab = key;
    showPanel();
  });
}

function showPanel() {
  document.getElementById("panel").replaceChildren(PANELS[tab][1]());
}

function postPanel() {
  const { data, details } = current;
  const text = h("div", { className: "post" });
  const chosen = () => (version === "draft" && details.draft ? details.draft : data.result.post);

  const show = () => {
    const post = chosen();
    const { image_prompt: image, video_prompt: video, carousel } = data.result.media;
    const section = (title, ...content) => h("section", {}, h("h3", {}, title), ...content);
    text.replaceChildren(
      section("Gancho", h("p", { className: "hook" }, post.hook)),
      section("Texto", h("p", {}, post.body)),
      section("Chamada final", h("p", {}, post.cta)),
    );
    if (post !== data.result.post) return;
    if (carousel.length) text.append(section("Carrossel", h("ol", {}, carousel.map((item) => h("li", {}, item)))));
    if (image) text.append(section("Sugestão de imagem", h("p", {}, image)));
    if (video) text.append(section("Sugestão de vídeo", h("p", {}, video)));
  };
  show();

  const copy = h("button", { className: "primary", type: "button" }, "Copiar post");
  copy.addEventListener("click", async () => {
    const { hook, body, cta } = chosen();
    try {
      await navigator.clipboard.writeText([hook, body, cta].join("\n\n"));
      copy.textContent = "Copiado";
    } catch {
      copy.textContent = "Não deu para copiar";
    }
    setTimeout(() => (copy.textContent = "Copiar post"), 1500);
  });

  const versions = details.draft
    ? toggles("switch", { final: "Revisado", draft: "Rascunho" }, version, (key) => {
        version = key;
        show();
      })
    : h("span");
  return h("div", {}, h("div", { className: "row apart" }, versions, copy), text, actions(true));
}

function actions(canRepeat) {
  const { id, details } = current;
  const row = h("div", { className: "row" });
  const button = (text, className, onClick) => {
    const element = h("button", { className, type: "button" }, text);
    element.addEventListener("click", onClick);
    return element;
  };

  const start = () =>
    row.replaceChildren(
      ...(canRepeat
        ? [
            button("Repetir pedido", "quiet", () => {
              prefill = details;
              location.hash = "novo";
            }),
          ]
        : []),
      button("Apagar", "quiet danger", confirm),
    );
  const confirm = () => {
    const cancel = button("Cancelar", "quiet", start);
    row.replaceChildren(
      "Apagar este post e o desempenho dele?",
      button("Apagar", "quiet danger", async (event) => {
        event.target.disabled = true;
        try {
          await request("DELETE", `/generations/${id}`);
        } catch (error) {
          if (error.status !== 404) {
            row.append(h("span", { className: "s-bad" }, `Não foi possível apagar. ${error.message}`));
            return;
          }
        }
        items = items.filter((item) => item.generation_id !== id);
        location.hash = items[0]?.generation_id ?? "novo";
        showHistory();
      }),
      cancel,
    );
    cancel.focus();
  };
  start();
  return row;
}

// ---------- desempenho

function performancePanel() {
  const { id, details } = current;
  const platform = PLATFORMS[details.platform] ?? details.platform;
  const fields = { likes: "Curtidas", comments: "Comentários", shares: "Compartilhamentos", impressions: "Impressões" };
  const inputs = Object.fromEntries(
    Object.keys(fields).map((key) => [
      key,
      h("input", { id: key, type: "number", min: key === "impressions" ? 1 : 0, step: 1, required: true }),
    ]),
  );
  const output = h("output", {}, "–");
  const button = h("button", { className: "primary" }, "Registrar desempenho");
  const note = h("span", { className: "soft" });
  note.setAttribute("role", "status");

  const read = () => {
    const metrics = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, Number(input.value)]));
    const interactions = metrics.likes + metrics.comments + metrics.shares;
    return { ...metrics, engagement_rate: metrics.impressions ? interactions / metrics.impressions : 0 };
  };
  const update = () => {
    const metrics = read();
    const tooHigh = metrics.impressions > 0 && metrics.engagement_rate > 1;
    inputs.impressions.setCustomValidity(tooHigh ? "As impressões não podem ser menos que as interações." : "");
    output.textContent = metrics.impressions > 0 && !tooHigh ? percent(metrics.engagement_rate) : "–";
  };

  const form = h(
    "form",
    { className: "form" },
    h(
      "div",
      { className: "pair" },
      Object.entries(fields).map(([key, text]) => h("div", {}, h("label", { htmlFor: key }, text), inputs[key])),
    ),
    h("div", { className: "row rate" }, output, h("span", { className: "soft" }, "de engajamento, calculado a partir dos números acima")),
    h("div", { className: "row" }, button, note),
  );
  form.addEventListener("input", update);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    button.disabled = true;
    note.className = "soft";
    note.textContent = "";
    try {
      await request("POST", "/performance-events", {
        generation_id: id,
        platform: details.platform,
        metrics: read(),
      });
      const updated = await request("GET", `/generations/${id}/details`);
      if (current?.id === id) current.details = updated;
      form.reset();
      update();
      saved.replaceChildren(...measures(updated.performance));
      note.textContent = "Registrado.";
    } catch (error) {
      note.className = "s-bad";
      note.textContent =
        error.status === 503
          ? "Não foi possível registrar: o Ollama está fechado."
          : `Não foi possível registrar. ${error.message}`;
    }
    button.disabled = false;
  });

  const saved = h("div", {}, measures(details.performance));
  return h(
    "div",
    {},
    h("p", { className: "soft" }, `Informe os números do post publicado. Os próximos posts do ${platform} levam isso em conta.`),
    form,
    saved,
  );
}

function measures(rows) {
  if (!rows.length) return [];
  return [
    h(
      "div",
      { className: "saved" },
      h("h3", {}, "Já registrado"),
      rows.length > 1 ? h("p", { className: "soft" }, "Só a medição mais recente vale para os próximos posts.") : null,
      rows.map(({ metrics, created_at }) =>
        h(
          "div",
          {},
          h("b", {}, `${percent(metrics.engagement_rate)} de engajamento`),
          h(
            "p",
            { className: "soft" },
            [
              plural(metrics.likes, "curtida", "curtidas"),
              plural(metrics.comments, "comentário", "comentários"),
              plural(metrics.shares, "compartilhamento", "compartilhamentos"),
              plural(metrics.impressions, "impressão", "impressões"),
            ].join(", ") + ` · ${when(created_at)}`,
          ),
        ),
      ),
    ),
  ];
}

// ---------- por dentro

function calls() {
  const { data, details } = current;
  const list = details.calls.map((call, index) => {
    const repairs = data.metadata.steps.find((step) => step.name === call.step_name)?.repair_attempts ?? 0;
    const facts = [`${plural(call.tokens_in, "token lido", "tokens lidos")}, ${plural(call.tokens_out, "escrito", "escritos")}.`];
    if (call.error) facts.push(`A resposta não foi aproveitada: ${call.error}`);
    else if (repairs) facts.push(`O formato da resposta precisou de ${plural(repairs, "conserto", "consertos")}.`);

    return h(
      "details",
      { className: "call", open: index === 0 },
      h(
        "summary",
        {},
        h("b", {}, STEPS[call.step_name]?.[0] ?? call.step_name),
        h("span", { className: "soft" }, `${call.model} · ${duration(call.latency_ms, true)}`),
      ),
      h(
        "div",
        {},
        h("p", { className: call.error ? "s-bad" : "soft" }, facts.join(" ")),
        call.raw_output ? h("div", {}, h("p", { className: "label" }, "Resposta do modelo"), h("pre", {}, call.raw_output)) : null,
        h(
          "div",
          {},
          h("p", { className: "label" }, "Material consultado"),
          call.documents.length
            ? h(
                "ul",
                { className: "docs" },
                call.documents.map((item) =>
                  h(
                    "li",
                    { className: item.doc_type },
                    h("span", { className: "soft" }, DOCUMENTS[item.doc_type] ?? item.doc_type),
                    h("span", { className: "text" }, item.content_preview),
                  ),
                ),
              )
            : h("p", { className: "soft" }, "Nenhum."),
        ),
        h("div", {}, h("p", { className: "label" }, `Prompt enviado (${call.prompt_version})`), h("pre", {}, call.prompt)),
      ),
    );
  });
  return h("div", {}, list.length ? list : h("p", { className: "soft" }, "Nenhuma chamada registrada."));
}

// ---------- falha

function explain({ code, message }) {
  if (/connection attempts failed/i.test(message))
    return ["O modelo não respondeu", "O Ollama estava fechado durante a geração. Abra o Ollama e tente de novo."];
  if (code === "repair_exhausted")
    return ["O modelo respondeu fora do formato", "Nem os consertos automáticos resolveram. Costuma dar certo tentando de novo."];
  if (code === "step_timeout")
    return ["A geração passou do tempo limite", "Tente de novo com menos posts na fila."];
  if (message === "Unknown step failure.")
    return ["A geração foi interrompida", "A aplicação foi desligada durante a última tentativa. Tente de novo."];
  if (message === "Worker execution failed.")
    return [
      "O modelo demorou demais para responder",
      "Cada chamada tem 120 segundos. Se acontecer sempre, confira se o Ollama está usando a placa de vídeo.",
    ];
  return ["A geração falhou", "Tente de novo. Se continuar, veja o detalhe técnico abaixo."];
}

function failure() {
  const { data, details } = current;
  const error = data.errors[0];
  const [title, text] = explain(error);
  const retry = h("button", { className: "primary", type: "button" }, "Tentar de novo");
  retry.addEventListener("click", async () => {
    retry.disabled = true;
    try {
      await generate(details);
    } catch (problem) {
      retry.disabled = false;
      retry.after(h("p", { className: "s-bad" }, problem.message));
    }
  });
  return h(
    "div",
    { className: "fail" },
    h("h2", {}, title),
    h("p", {}, text),
    retry,
    h("details", { className: "soft" }, h("summary", {}, "Detalhe técnico"), h("p", {}, `${error.code}: ${error.message}`)),
  );
}

// ---------- navegação e atualização

function navigate() {
  const target = location.hash.slice(1);
  tab = "post";
  version = "final";
  showHistory();
  if (target && target !== "novo") {
    current = null;
    main.replaceChildren();
    openGeneration(target);
  } else if (!target && items.length) {
    location.replace(`#${items[0].generation_id}`);
  } else {
    showForm();
  }
}

let busy = false;
let ticks = 0;
async function tick() {
  ticks += 1;
  if (current && isPending(current.data.status)) showTrack();
  if (busy || document.hidden) return;
  busy = true;
  try {
    if (ticks % (offline ? 2 : 10) === 0) await checkHealth();
    if (!offline && ticks % 2 === 0) {
      if (items.some((item) => isPending(item.status))) await loadHistory();
      const id = location.hash.slice(1);
      // Sem `current`, a abertura falhou com a aplicação desligada: tenta de novo.
      if (current ? isPending(current.data.status) : id && id !== "novo" && !main.childElementCount) {
        await openGeneration(id);
      }
    }
  } catch {
    // Falhas de rede já viram aviso no topo; a próxima volta tenta de novo.
  } finally {
    busy = false;
  }
}

async function start() {
  await Promise.allSettled([checkHealth(), loadHistory()]);
  addEventListener("hashchange", navigate);
  navigate();
  setInterval(tick, 1000);
}

start();
