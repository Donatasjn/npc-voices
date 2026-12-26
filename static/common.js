// Общее для страниц мастера и игрока.

const SVG_NS = "http://www.w3.org/2000/svg";
const ICONS = {
  back: "M15 5l-7 7 7 7",
  send: "M4 12l16-8-6 16-3-7-7-1z",
  close: "M6 6l12 12M18 6L6 18",
  check: "M5 13l4 4L19 7",
  download: "M12 4v11M7 11l5 5 5-5M5 20h14",
  copy: "M9 9h10v11H9zM5 15V4h10",
};

// Двадцатигранник: знак программы и её индикатор ожидания.
const DIE = "M12 2.5l8.2 4.75v9.5L12 21.5l-8.2-4.75v-9.5zM12 7l4.8 8H7.200zM12 2.500V7M3.800 7.250L12 7l8.200.250M3.800 16.750L7.200 15l-3.400-7.750M20.200 16.750L16.800 15l3.400-7.750M7.200 15l4.800 6.500 4.800-6.500";

/** Создаёт элемент. Текст всегда вставляется как текст, поэтому чужая разметка не сработает. */
export function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name === "class") element.className = value;
    else if (name in element && typeof value !== "string") element[name] = value;
    else if (name === "value") element.value = value;
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

export function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("icon");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

export function die(className = "die") {
  const svg = icon("close");
  svg.setAttribute("class", className);
  svg.firstChild.setAttribute("d", DIE);
  return svg;
}

export const emblem = () => h("div", { class: "emblem" }, die());

/** Идёт поиск или ожидание, время которого неизвестно. */
export const searching = (text) => h("div", { class: "searching" }, die("die rolling"), h("span", {}, text));

const CODE_LENGTH = 6;
const cleanCode = (text) => {
  const link = text.match(/[?&]code=(\w+)/); // можно вставить и всю ссылку-приглашение
  return (link ? link[1] : text).toUpperCase().replace(/[^2-9A-HJ-NP-Z]/g, "").slice(0, CODE_LENGTH);
};

/** Поле кода партии: настоящее поле ввода лежит поверх шести клеток. */
export function codeField({ value = "", onchange, onfull } = {}) {
  const cells = Array.from({ length: CODE_LENGTH }, () => h("span", { class: "cell" }));
  const input = h("input", {
    name: "code", required: true, "aria-label": "Код партии", autocomplete: "off", autocapitalize: "characters", spellcheck: "false", inputmode: "text",
  });
  function draw() {
    cells.forEach((cell, i) => {
      const letter = input.value[i] ?? "";
      if (cell.textContent !== letter) cell.replaceChildren(letter && h("b", {}, letter));
      cell.classList.toggle("next", i === Math.min(input.value.length, CODE_LENGTH - 1));
    });
  }
  input.value = cleanCode(value);
  draw();
  input.addEventListener("input", () => {
    const before = input.value;
    input.value = cleanCode(before);
    draw();
    onchange?.();
    if (input.value.length === CODE_LENGTH) onfull?.();
  });
  return {
    input,
    element: h("div", { class: "code" }, h("div", { class: "cells", "aria-hidden": "true" }, ...cells), input),
    get value() { return input.value; },
    get full() { return input.value.length === CODE_LENGTH; },
    focus: () => input.focus(),
  };
}

/** Строка о состоянии ИИ. Скачивает его только мастерская, здесь мы лишь показываем, что есть. */
export function aiLine(api) {
  const element = h("div", { class: "ai-line", role: "status" });
  let drawn = "";
  const loop = poll(async () => {
    const ai = await api("GET", "/api/m/ai");
    const snapshot = JSON.stringify(ai);
    if (snapshot === drawn) return;
    drawn = snapshot;
    const good = ["installed", "ready", "cloud"].includes(ai.status);
    element.className = `ai-line ${good ? "ok" : ""}`;
    element.replaceChildren(icon(good ? "check" : "download"), h("span", {}, good ? `${ai.title}, всё готово` : `${ai.title}. ${ai.detail}`));
  }, 3000);
  return { element, stop: loop.stop };
}

export class ApiError extends Error {
  constructor(status, message, data = {}) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

export function makeApi(getToken, onUnauthorized) {
  return async function api(method, path, body) {
    const headers = { Authorization: `Bearer ${getToken() ?? ""}` };
    const raw = body instanceof FormData || body instanceof Blob;
    if (body !== undefined && !raw) headers["Content-Type"] = "application/json";
    let response;
    try {
      response = await fetch(path, { method, headers, body: raw || body === undefined ? body : JSON.stringify(body) });
    } catch {
      throw new ApiError(0, location.hostname === "localhost"
        ? "Программа «Голоса NPC» закрыта. Запустите её снова."
        : "Нет связи с компьютером мастера. Проверьте интернет или Wi-Fi.");
    }
    // Так отвечает сервис ссылок, пока связь с компьютером мастера прервана.
    if ([502, 503, 504].includes(response.status)) throw new ApiError(0, "Компьютер мастера сейчас не на связи.");
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new ApiError(response.status, data.error ?? `Ошибка сервера (${response.status}).`, data);
      if (response.status === 401) onUnauthorized?.(error);
      throw error;
    }
    return data;
  };
}

export function toast(message, kind = "info") {
  let box = document.querySelector(".toasts");
  if (!box) {
    box = h("div", { class: "toasts", popover: "manual", role: "status", "aria-live": "polite" });
    document.body.append(box);
  }
  if (box.showPopover) { // на старых телефонах его нет, там хватит обычного блока
    if (box.matches(":popover-open")) box.hidePopover();
    box.showPopover(); // заново, чтобы оказаться поверх открытого окна
  }
  const item = h("div", { class: `toast ${kind}` }, message);
  box.append(item);
  setTimeout(() => item.remove(), kind === "error" ? 7000 : 3500);
}

/** Выполняет действие кнопки: блокирует её на время запроса и показывает ошибку. */
export async function busy(button, action) {
  button.disabled = true;
  try {
    return await action();
  } catch (error) {
    if (!(error instanceof ApiError)) console.error(error);
    if (error.status !== 401) toast(error.message, "error");
    return undefined;
  } finally {
    button.disabled = false;
  }
}

export function openDialog(title, ...content) {
  const dialog = h("dialog", { "aria-label": title });
  dialog.append(
    h("div", { class: "dialog-head" },
      h("h2", {}, title),
      h("button", { class: "icon-button", type: "button", "aria-label": "Закрыть", onclick: () => dialog.close() }, icon("close"))),
    ...content.filter(Boolean),
  );
  dialog.addEventListener("close", () => setTimeout(() => dialog.remove(), 200)); // окно ещё исчезает
  dialog.addEventListener("click", (event) => event.target === dialog && dialog.close());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

/** Опасные действия всегда подтверждаются. */
export function confirmDanger(title, text, actionLabel) {
  return new Promise((resolve) => {
    let answer = false;
    const dialog = openDialog(title,
      h("p", {}, text),
      h("div", { class: "row end" },
        h("button", { type: "button", onclick: () => dialog.close() }, "Отмена"),
        h("button", { class: "danger", type: "button", onclick: () => { answer = true; dialog.close(); } }, actionLabel)));
    dialog.addEventListener("close", () => resolve(answer));
  });
}

export async function copyText(text, input, done = "Ссылка скопирована.") {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // Буфер обмена недоступен по http, кроме localhost.
    if (!input) {
      toast(`Скопируйте вручную: ${text}`);
      return;
    }
    input.select();
    if (!document.execCommand("copy")) {
      toast("Ссылка выделена, скопируйте её вручную.");
      return;
    }
  }
  toast(done);
}

export function avatar(npc, size = "") {
  if (npc.has_avatar) {
    return h("img", { class: `avatar ${size}`, src: `/api/avatar/${npc.id}?v=${npc.avatar_rev}`, alt: "" });
  }
  return h("span", { class: `avatar letter ${size}`, "aria-hidden": "true" }, (npc.name || "?").slice(0, 1).toUpperCase());
}

/** wrapper - если само поле лежит внутри другого элемента, как у кода партии. */
export function field(label, control, hint, wrapper = control) {
  const id = `f${Math.random().toString(36).slice(2)}`;
  control.id = id;
  if (hint) control.setAttribute("aria-describedby", `${id}h`);
  return h("div", { class: "field" },
    h("label", { for: id }, label),
    hint && h("p", { class: "hint", id: `${id}h` }, hint),
    wrapper);
}

export function autoGrow(area) {
  const fit = () => {
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight + 2}px`;
  };
  area.addEventListener("input", fit);
  requestAnimationFrame(fit);
  return area;
}

/** Повторяет запрос, пока страница открыта; скрытая вкладка сервер не дёргает. */
export function poll(task, delay) {
  let timer;
  let stopped = false;
  let running = null;
  async function run() {
    clearTimeout(timer);
    if (stopped) return;
    if (!document.hidden) {
      try {
        await task();
        document.body.classList.remove("offline");
      } catch (error) {
        if (error.status === 0) document.body.classList.add("offline");
        else if (!(error instanceof ApiError)) console.error(error);
        else if (error.status === 404) { stop(); toast(error.message, "error"); location.hash = "#/"; }
      }
    }
    if (!stopped) timer = setTimeout(now, typeof delay === "function" ? delay() : delay);
  }
  function now() {
    running ??= run().finally(() => { running = null; });
    return running;
  }
  function stop() {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", now);
  }
  document.addEventListener("visibilitychange", now);
  now();
  return { now, stop };
}

/** Жесты в *звёздочках* показываем курсивом. */
function richText(text) {
  return text.split(/(\*[^*\n]+\*)/g).filter(Boolean).map((part) =>
    /^\*[^*\n]+\*$/.test(part) ? h("em", {}, part.slice(1, -1)) : part);
}

/**
 * Лента разговора.
 * load(after) возвращает новые сообщения; names - подписи; retry есть только у игрока.
 */
export function chatFeed({ load, npc, names, emptyText, retry, onData }) {
  const list = h("div", { class: "messages", role: "log", "aria-live": "polite" });
  const tail = h("div", { class: "tail" });
  const scroller = h("div", { class: "scroller" }, list, tail);
  let firstId = 0;
  let lastId = 0;
  let status = "idle";
  let opened = false;

  function bubble(message) {
    const label = message.kind === "hint" ? "Подсказка персонажу"
      : message.by_master ? `${names.npc} (написал мастер)`
      : names[message.kind];
    // Прежние реплики стоят на месте, движутся только новые. Ответ персонажа уже был виден, пока он «говорил».
    const fresh = opened && message.kind !== "npc" ? "fresh" : "";
    return h("div", { class: `bubble ${message.kind} ${fresh}` },
      h("span", { class: "who" }, label),
      h("div", { class: "text" }, ...richText(message.text)));
  }

  let tailDrawn = "";
  function drawTail(data) {
    const snapshot = JSON.stringify([data.status, data.partial, data.error, list.childElementCount]);
    if (snapshot === tailDrawn) return;
    const speaking = tailDrawn.startsWith(`["thinking"`);
    tailDrawn = snapshot;
    tail.replaceChildren();
    if (data.status === "thinking") {
      tail.append(h("div", { class: `bubble npc ${speaking ? "" : "fresh"}` },
        h("span", { class: "who" }, names.npc),
        data.partial
          ? h("div", { class: "text" }, ...richText(data.partial))
          : h("div", { class: "dots", role: "img", "aria-label": "Персонаж отвечает" }, h("i"), h("i"), h("i"))));
    } else if (data.status === "stuck") {
      tail.append(h("div", { class: "notice error" },
        h("span", {}, data.error),
        retry && h("button", { type: "button", onclick: (event) => busy(event.target, async () => { await retry(); await loop.now(); }) }, "Повторить")));
    } else if (!list.childElementCount) {
      tail.append(h("div", { class: "empty" }, avatar(npc, "huge"), h("p", {}, ...richText(emptyText))));
    }
  }

  async function refresh() {
    let data = await load(lastId);
    if (firstId && data.first_id !== firstId) { // мастер очистил разговор
      list.replaceChildren();
      lastId = 0;
      data = await load(0);
    }
    firstId = data.first_id;
    const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120;
    for (const message of data.messages) {
      if (message.id <= lastId) continue;
      list.append(bubble(message));
      lastId = message.id;
    }
    status = data.status;
    opened = true;
    drawTail(data);
    onData?.(data);
    if (atBottom) scroller.scrollTop = scroller.scrollHeight;
  }

  const loop = poll(refresh, () => (status === "thinking" ? 500 : 3000));
  return {
    element: scroller,
    stop: loop.stop,
    async update() {
      await loop.now(); // мог идти запрос, начатый до отправки
      await loop.now();
      scroller.scrollTop = scroller.scrollHeight;
    },
  };
}

/** Поле ввода реплики. submit возвращает промис; при ошибке текст остаётся в поле. */
export function composer({ label, placeholder, submit }) {
  const area = autoGrow(h("textarea", { rows: 1, maxLength: 2000, "aria-label": label, placeholder }));
  const button = h("button", { class: "primary send", "aria-label": "Отправить" }, icon("send"));
  const form = h("form", { class: "composer" }, area, button);
  let blocked = false;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = area.value.trim();
    if (!text || button.disabled) return;
    busy(button, async () => {
      await submit(text);
      area.value = "";
      area.dispatchEvent(new Event("input"));
    }).finally(() => { button.disabled = blocked; });
  });
  area.addEventListener("keydown", (event) => {
    const phone = matchMedia("(pointer: coarse)").matches;
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !phone) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  return {
    element: form,
    setBlocked(value) {
      if (value !== blocked) button.disabled = value;
      blocked = value;
    },
  };
}

/** Простая маршрутизация по #/адресу. Страница может вернуть функцию очистки. */
export function router(root, routes) {
  let cleanup;
  let turn = 0;
  async function show() {
    const mine = ++turn;
    cleanup?.();
    cleanup = undefined;
    const path = location.hash.replace(/^#/, "") || "/";
    for (const [pattern, page] of routes) {
      const match = path.match(pattern);
      if (!match) continue;
      // Своя обёртка: если уйти раньше, чем страница загрузилась, она допишет себя в пустоту.
      const view = h("div", { class: "view" });
      root.replaceChildren(view);
      try {
        const result = await page(view, ...match.slice(1));
        if (mine === turn) cleanup = result;
        else result?.();
      } catch (error) {
        if (!(error instanceof ApiError)) console.error(error);
        if (mine === turn && error.status !== 401) {
          root.replaceChildren(h("main", { class: "page" },
            h("div", { class: "notice error" }, h("span", {}, error.message),
              h("button", { type: "button", onclick: show }, "Повторить"))));
        }
      }
      return;
    }
    location.hash = "#/";
  }
  addEventListener("hashchange", show);
  show();
  return show;
}
