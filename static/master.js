import {
  autoGrow, avatar, busy, chatFeed, composer, confirmDanger, copyText, emblem, field, h, icon, makeApi, openDialog, poll, router, toast,
} from "./common.js";

const KEY = "npc-master-key";
const app = document.getElementById("app");

const arrived = location.hash.match(/^#key=([\w-]+)$/);
if (arrived) {
  localStorage.setItem(KEY, arrived[1]);
  history.replaceState(null, "", "/master#/");
}

const api = makeApi(() => localStorage.getItem(KEY), () => {
  localStorage.removeItem(KEY);
  loginPage();
});

/** Другие устройства входят по паролю. Окно на компьютере мастера приходит сразу с ключом. */
function loginPage() {
  ai.stop();
  const password = h("input", { type: "password", required: true, autocomplete: "current-password" });
  const button = h("button", { class: "primary wide" }, "Войти в мастерскую");
  app.replaceChildren(h("div", { class: "view" }, h("main", { class: "page narrow" },
    h("div", { class: "hero small" }, emblem(), h("h1", {}, "Мастерская"), h("p", { class: "lead" }, "Сюда заходит только мастер.")),
    h("form", {
      class: "stack panel",
      onsubmit: (event) => {
        event.preventDefault();
        busy(button, async () => {
          localStorage.setItem(KEY, (await api("POST", "/api/master/login", { password: password.value })).key);
          location.reload();
        });
      },
    },
    field("Пароль мастера", password, "Его задают в настройках мастерской на компьютере, где запущена программа."), button),
    h("p", { class: "footnote" }, h("a", { href: "/" }, "Я игрок")))));
  password.focus();
}

/** Полоса сверху: ИИ скачивается, просыпается или просит помощи. Когда всё готово, её нет. */
const ai = (() => {
  const strip = document.getElementById("ai");
  let drawn = "";
  let worked = false;
  let loop;
  async function look() {
    const state = await api("GET", "/api/m/ai");
    const working = ["loading", "progress"].includes(state.status);
    if (working) worked = true;
    if (state.status === "ready") {
      if (worked) toast("ИИ готов, персонажи ждут игроков.", "ok");
      worked = false;
    }
    const snapshot = JSON.stringify(state);
    if (snapshot === drawn) return;
    const samePart = drawn && JSON.parse(drawn).status === state.status && state.status === "progress";
    drawn = snapshot;
    const calm = !working && state.status !== "problem";
    strip.classList.toggle("open", !calm);
    if (calm) return;
    if (!samePart) {
      strip.replaceChildren(h("div", { class: `ai-strip ${state.status}` },
        h("div", { class: "ai-text" }, h("b", {}, ""), h("span", {}, "")),
        state.status === "problem" && h("button", { type: "button", onclick: (event) => busy(event.target, start) }, "Повторить"),
        working && h("div", { class: `track ${state.status === "loading" ? "endless" : ""}` }, h("i"))));
    }
    strip.querySelector("b").textContent = state.title;
    strip.querySelector("span").textContent = state.detail;
    if (state.status === "progress") strip.querySelector(".track i").style.transform = `scaleX(${state.fraction})`;
  }
  async function start() {
    await api("POST", "/api/m/ai");
    await loop.now();
  }
  return {
    begin() { loop = poll(look, 1000); start().catch(() => {}); },
    again: () => loop?.now(),
    stop() { loop?.stop(); strip.classList.remove("open"); strip.replaceChildren(); },
  };
})();
const areaInput = (value, rows = 3, props = {}) => autoGrow(h("textarea", { rows, value: value ?? "", ...props }));

// --- ссылки и приглашения ---
const WAYS = {
  wifi: ["Рядом, по Wi-Fi", "Телефон должен быть в той же сети Wi-Fi, что и компьютер."],
  net: ["Через интернет", "Откроется из любого места, пока у вас запущено приложение. Ссылка постоянная, в следующий раз будет та же."],
};

/** Окно со ссылкой и QR-кодом. Способ выбирает мастер: домашняя сеть или интернет. */
async function shareDialog(title, note, path, extra) {
  const { lan } = await api("GET", "/api/m/state");
  let tunnel = await api("GET", "/api/m/tunnel");
  const body = h("div", { class: "stack" });
  const reach = h("p", { class: "hint" });
  let way = tunnel.status === "on" ? "net" : "wifi";
  let watcher;

  function linkView(bases, ...more) {
    const link = h("input", { readOnly: true, "aria-label": "Ссылка" });
    const image = h("img", { class: "qr", alt: "QR-код со ссылкой" });
    const draw = (base) => busy(copy, async () => {
      link.value = base + path;
      image.src = (await api("POST", "/api/m/qr", { text: link.value })).image;
    });
    const copy = h("button", { type: "button", onclick: () => copyText(link.value, link) }, "Скопировать");
    draw(bases[0]);
    return [image, h("div", { class: "row" }, link, copy),
      bases.length > 1 && field("Адрес компьютера",
        h("select", { onchange: (event) => draw(event.target.value) }, ...bases.map((base) => h("option", { value: base }, base))),
        "Если ссылка не открывается, выберите другой адрес."),
      ...more].filter(Boolean);
  }

  async function switchTunnel(on) {
    tunnel = await api("POST", "/api/m/tunnel", { on });
    draw();
  }

  function netView() {
    if (tunnel.status === "on") {
      return linkView([tunnel.url],
        tunnel.detail && h("div", { class: "notice" }, h("span", {}, tunnel.detail)),
        h("button", { class: "danger-text", type: "button", onclick: (event) => busy(event.target, () => switchTunnel(false)) }, "Выключить доступ через интернет"));
    }
    if (tunnel.status === "starting") {
      return [h("div", { class: "notice" }, h("span", {}, tunnel.detail)), h("div", { class: "dots" }, h("i"), h("i"), h("i"))];
    }
    const start = (label) => h("button", { class: "primary", type: "button", onclick: (event) => busy(event.target, () => switchTunnel(true)) }, label);
    if (tunnel.status === "problem") return [h("div", { class: "notice error" }, h("span", {}, tunnel.detail)), start("Попробовать снова")];
    return [
      h("p", {}, "Программа создаст защищённую ссылку через бесплатный сервис srv.us. Давайте её только тем, кого зовёте в игру. Выключить доступ можно в любой момент."),
      start("Включить доступ через интернет"),
    ];
  }

  function draw() {
    watcher?.stop();
    watcher = undefined;
    reach.textContent = tunnel.status === "on"
      ? "Код работает отовсюду: и в вашей сети Wi-Fi, и через интернет."
      : "Сейчас код работает только в вашей сети Wi-Fi. Чтобы он работал отовсюду, включите доступ через интернет.";
    const wifi = lan.length ? lan : [location.origin];
    body.replaceChildren(h("p", { class: "hint" }, WAYS[way][1]), ...(way === "wifi" ? linkView(wifi) : netView()));
    if (way === "net" && tunnel.status !== "off") {
      const before = JSON.stringify(tunnel);
      watcher = poll(async () => {
        tunnel = await api("GET", "/api/m/tunnel");
        if (JSON.stringify(tunnel) !== before) draw();
      }, 1500);
    }
  }

  const switcher = h("div", { class: "segments flat", role: "radiogroup", "aria-label": "Как подключиться" },
    ...Object.entries(WAYS).map(([key, [label]]) => h("label", {},
      h("input", { type: "radio", name: "way", checked: key === way, onchange: () => { way = key; draw(); } }),
      h("span", {}, label))));
  draw();
  openDialog(title, extra, extra && reach, note && h("p", {}, note), switcher, body).addEventListener("close", () => watcher?.stop());
}

const invite = (session) => shareDialog("Пригласить игроков",
  "Или пусть наведут камеру на QR-код: игра сразу откроется в браузере.",
  `/?code=${session.code}`,
  h("div", { class: "party-code" },
    h("p", {}, "Игрок вводит этот код в программе или в приложении на телефоне:"),
    h("div", { class: "cells", "aria-label": `Код партии ${session.code}` }, ...[...session.code].map((letter) => h("span", { class: "cell" }, h("b", {}, letter))))));

const masterOnPhone = () => shareDialog("Открыть мастерскую на телефоне",
  "Эта ссылка даёт полный доступ мастера. Игрокам её не показывайте.",
  `/master#key=${localStorage.getItem(KEY)}`);
// --- список партий ---
async function homePage(root) {
  const state = await api("GET", "/api/m/state");
  const name = h("input", { required: true, maxLength: 80, autocomplete: "off" });
  const button = h("button", { class: "primary" }, "Создать партию");
  root.append(
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: "/", "aria-label": "На главный экран" }, icon("back")),
      h("h1", {}, "Мастерская"),
      h("div", { class: "row" },
        h("button", { type: "button", onclick: (event) => busy(event.target, masterOnPhone) }, "Открыть на телефоне"),
        h("a", { class: "button", href: "#/settings" }, "Настройки"))),
    h("main", { class: "page" },
      h("h2", {}, "Партии"),
      state.sessions.length
        ? h("div", { class: "cards arrive" }, ...state.sessions.map((session) =>
          h("a", { class: "card", href: `#/s/${session.id}` },
            h("div", { class: "card-text" },
              h("h3", {}, session.name),
              h("p", { class: "role-line" }, `Код ${session.code} · персонажей: ${session.npc_count} · игроков: ${session.player_count}`)))))
        : h("div", { class: "empty" }, emblem(), h("p", {}, "Партий пока нет. Создайте первую, чтобы добавить персонажей и позвать игроков.")),
      h("form", {
        class: "inline-form",
        onsubmit: (event) => {
          event.preventDefault();
          busy(button, async () => {
            const session = await api("POST", "/api/m/sessions", { name: name.value });
            location.hash = `#/s/${session.id}`;
          });
        },
      }, field("Название новой партии", name), button)));
}

// --- партия ---
const TABS = [["", "Персонажи"], ["chats", "Разговоры"], ["players", "Игроки"], ["party", "Партия"]];

async function sessionPage(root, id, tab = "") {
  let data = await api("GET", `/api/m/sessions/${id}`);
  const paused = h("button", {
    type: "button",
    onclick: () => busy(paused, async () => {
      await api("PATCH", `/api/m/sessions/${id}`, { paused: !data.session.paused });
      await loop.now();
      await loop.now();
    }),
  });
  const title = h("h1");
  const code = h("button", {
    class: "code-chip", type: "button", title: "Скопировать код партии",
    onclick: () => copyText(data.session.code, null, "Код скопирован."),
  }, h("span", {}, data.session.code), icon("copy"));
  const knocking = h("div", { class: "stack", role: "status" });
  const body = h("div", { class: "stack" });
  root.append(
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: "#/", "aria-label": "К списку партий" }, icon("back")),
      title, code,
      h("div", { class: "row" }, paused,
        h("button", { class: "primary", type: "button", onclick: (event) => busy(event.target, () => invite(data.session)) }, "Пригласить игроков"))),
    h("nav", { class: "tabs", "aria-label": "Разделы партии" }, ...TABS.map(([key, label]) =>
      h("a", { href: `#/s/${id}${key && `/${key}`}`, "aria-current": key === tab ? "page" : undefined }, label))),
    h("main", { class: "page" }, knocking, body));

  let known = "";
  function drawReturns() {
    const snapshot = JSON.stringify(data.returns);
    if (snapshot === known) return;
    known = snapshot;
    knocking.replaceChildren(...data.returns.map(({ id: key, name }) => {
      const answer = (allow) => (event) => busy(event.target, async () => {
        await api("POST", `/api/m/returns/${key}`, { allow });
        await loop.now();
        await loop.now();
      });
      return h("div", { class: "notice" },
        h("span", {}, `${name} просится обратно в партию. Убедитесь, что это тот самый игрок: он увидит прежние разговоры.`),
        h("div", { class: "row" },
          h("button", { type: "button", onclick: answer(true) }, "Впустить"),
          h("button", { type: "button", onclick: answer(false) }, "Отказать")));
    }));
  }

  const draw = { "": npcsTab, chats: chatsTab, players: playersTab, party: partyTab }[tab];
  let drawn = "";
  const loop = poll(async () => {
    data = await api("GET", `/api/m/sessions/${id}`);
    title.textContent = data.session.name;
    paused.textContent = data.session.paused ? "Продолжить разговоры" : "Поставить на паузу";
    paused.classList.toggle("warn", Boolean(data.session.paused));
    drawReturns();
    const snapshot = JSON.stringify(data);
    // Форму партии перерисовывать нельзя: мастер может в ней печатать.
    if (snapshot === drawn || (tab === "party" && drawn)) return;
    body.classList.toggle("arrive", !drawn);
    drawn = snapshot;
    body.replaceChildren(...draw(data, async () => { await loop.now(); await loop.now(); }));
  }, 3000);
  return loop.stop;
}

function npcsTab(data, refresh) {
  const id = data.session.id;
  const files = h("input", {
    type: "file", multiple: true, accept: ".txt,.md,.docx,.json", hidden: true,
    onchange: () => busy(load, async () => {
      const form = new FormData();
      for (const file of files.files) form.append("files", file);
      const result = await api("POST", `/api/m/sessions/${id}/import`, form);
      files.value = "";
      if (result.created.length) toast(`Загружено: ${result.created.map((npc) => npc.name).join(", ")}. Проверьте и откройте игрокам.`);
      for (const error of result.errors) toast(error, "error");
      await refresh();
    }),
  });
  const load = h("button", { type: "button", onclick: () => files.click() }, "Загрузить из файлов");
  return [
    h("div", { class: "row" },
      h("a", { class: "button primary", href: `#/s/${id}/npc/new` }, "Создать персонажа"), load, files),
    h("p", { class: "hint" }, "Подойдут .txt, .md, .docx и .json. Новые персонажи скрыты от игроков, пока вы их не откроете."),
    data.npcs.length
      ? h("div", { class: "cards" }, ...data.npcs.map((npc) => h("article", { class: "card npc-card" },
        avatar(npc, "big"),
        h("div", { class: "card-text" },
          h("h2", {}, npc.name),
          npc.role && h("p", { class: "role-line" }, npc.role),
          h("span", { class: `pill ${npc.visible ? "ok" : ""}` }, npc.visible ? "Доступен игрокам" : "Скрыт"),
          h("div", { class: "row" },
            h("button", {
              type: "button",
              onclick: (event) => busy(event.target, async () => {
                await api("PATCH", `/api/m/npcs/${npc.id}`, { visible: !npc.visible });
                await refresh();
              }),
            }, npc.visible ? "Скрыть" : "Открыть игрокам"),
            h("a", { class: "button", href: `#/s/${id}/npc/${npc.id}` }, "Изменить"))))))
      : h("p", { class: "empty" }, "Здесь появятся ваши персонажи. Создайте первого или загрузите готовые описания."),
  ];
}

function chatsTab(data) {
  const npcs = new Map(data.npcs.map((npc) => [npc.id, npc]));
  const players = new Map(data.players.map((player) => [player.id, player]));
  if (!data.chats.length) return [h("p", { class: "empty" }, "Разговоров пока нет. Здесь вы увидите каждую беседу игроков и сможете вмешаться.")];
  return [h("div", { class: "list" }, ...data.chats.map((chat) => {
    const npc = npcs.get(chat.npc_id);
    return h("a", { class: "list-row", href: `#/s/${data.session.id}/chat/${chat.npc_id}/${chat.player_id}` },
      avatar(npc),
      h("div", { class: "card-text" },
        h("h3", {}, `${players.get(chat.player_id).name} и ${npc.name}`),
        h("p", { class: "preview" }, `${chat.kind === "player" ? "Игрок: " : ""}${chat.text.replaceAll("*", "")}`)),
      chat.status !== "idle" && h("span", { class: `pill ${chat.status === "stuck" ? "bad" : "wait"}` }, chat.status === "stuck" ? "Нет ответа" : "Отвечает"));
  }))];
}

function playersTab(data, refresh) {
  if (!data.players.length) return [h("p", { class: "empty" }, "Пока никто не вошёл. Нажмите «Пригласить игроков» и покажите код.")];
  return [h("div", { class: "list" }, ...data.players.map((player) => h("div", { class: "list-row wrap" },
    h("div", { class: "card-text" }, h("h3", {}, player.name), h("p", { class: "preview full" }, player.about || "Без описания")),
    h("div", { class: "row" },
      h("button", {
        type: "button",
        onclick: (event) => busy(event.target, () => shareDialog(`Вернуть игрока: ${player.name}`,
          "Личная ссылка на случай, если игрок сменил телефон или браузер забыл вход.", `/#t=${player.token}`)),
      }, "Дать ссылку для возврата"),
      h("button", {
        class: "danger-text", type: "button",
        onclick: async (event) => {
          const button = event.target;
          if (await confirmDanger("Удалить игрока?", `${player.name} потеряет доступ, а разговоры этого игрока сотрутся без возможности вернуть.`, "Удалить игрока")) {
            await busy(button, async () => { await api("DELETE", `/api/m/players/${player.id}`); await refresh(); });
          }
        },
      }, "Удалить")))))];
}

function partyTab(data) {
  const { session } = data;
  const name = h("input", { required: true, maxLength: 80, value: session.name });
  const world = areaInput(session.world, 8, { maxLength: 20000 });
  const save = h("button", { class: "primary" }, "Сохранить партию");
  return [h("form", {
    class: "stack narrow",
    onsubmit: (event) => {
      event.preventDefault();
      busy(save, async () => {
        await api("PATCH", `/api/m/sessions/${session.id}`, { name: name.value, world: world.value });
        toast("Партия сохранена.");
      });
    },
  },
  field("Название", name),
  field("О мире", world, "Это знают все персонажи: эпоха, страна, магия, последние события. Тайны сюжета сюда не пишите."),
  h("div", { class: "row between" }, save,
    h("button", {
      class: "danger-text", type: "button",
      onclick: async (event) => {
        const button = event.target;
        if (await confirmDanger("Удалить партию?", `«${session.name}» исчезнет вместе со всеми персонажами, игроками и разговорами. Вернуть их не получится.`, "Удалить партию")) {
          await busy(button, async () => { await api("DELETE", `/api/m/sessions/${session.id}`); location.hash = "#/"; });
        }
      },
    }, "Удалить партию")))];
}

// --- карточка персонажа ---
const NPC_FIELDS = [
  ["personality", "Характер и история", "Как себя ведёт, чего хочет, чего боится, как относится к чужакам."],
  ["speech", "Манера речи", "Например: говорит коротко, ворчит, называет всех «голубчик»."],
  ["stats", "Характеристики", "В любом виде: Проницательность +5, Хитрость 14, трус, пьян."],
  ["knowledge", "Что знает и может рассказать", "Слухи, местные новости, люди, дороги. Этим он делится свободно."],
  ["limits", "Чего не знает или не обсуждает", "Поможет персонажу не выдумывать лишнего."],
];

function secretRow(secret = {}) {
  const text = areaInput(secret.text, 2, { maxLength: 4000 });
  const condition = areaInput(secret.condition, 1, { maxLength: 1000 });
  const locked = h("input", { type: "checkbox", checked: Boolean(secret.locked) });
  const row = h("fieldset", { class: "secret" },
    h("legend", {}, "Секрет"),
    field("Что скрывает", text),
    field("Когда расскажет", condition, "Например: если ему заплатят 10 золотых или упомянут дочь."),
    h("label", { class: "check" }, locked, h("span", {}, "Закрыт мастером: ИИ не узнает о секрете, пока вы не снимете отметку")),
    h("button", { class: "danger-text", type: "button", onclick: () => row.remove() }, "Убрать секрет"));
  row.read = () => ({ text: text.value, condition: condition.value, locked: locked.checked });
  return row;
}

/** Уменьшает фото с телефона до квадратного портрета. */
async function shrink(file) {
  const bitmap = await createImageBitmap(file).catch(() => { throw new Error("Не удалось открыть картинку. Выберите PNG, JPEG или WebP."); });
  const side = Math.min(bitmap.width, bitmap.height);
  const size = Math.min(side, 512);
  const canvas = h("canvas", { width: size, height: size });
  const context = canvas.getContext("2d");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, size, size);
  // Лицо обычно в верхней части вертикального портрета.
  context.drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 4, side, side, 0, 0, size, size);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.88));
}

async function exportNpc(npc) {
  const file = { ...npc };
  for (const key of ["id", "session_id", "visible", "has_avatar", "avatar_rev", "created"]) delete file[key];
  if (npc.has_avatar) {
    const blob = await (await fetch(`/api/avatar/${npc.id}?v=${npc.avatar_rev}`)).blob();
    file.avatar = await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.readAsDataURL(blob);
    });
  }
  const url = URL.createObjectURL(new Blob([JSON.stringify(file, null, 2)], { type: "application/json" }));
  h("a", { href: url, download: `${npc.name}.json` }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function npcPage(root, sessionId, npcId) {
  const isNew = npcId === "new";
  const data = await api("GET", `/api/m/sessions/${sessionId}`);
  const npc = isNew ? { secrets: [], visible: false } : data.npcs.find((item) => item.id === npcId);
  if (!npc) { location.hash = `#/s/${sessionId}`; return undefined; }

  const name = h("input", { required: true, maxLength: 80, value: npc.name ?? "", autocomplete: "off" });
  const role = h("input", { maxLength: 200, value: npc.role ?? "", autocomplete: "off" });
  const publicDesc = areaInput(npc.public_desc, 2, { maxLength: 2000 });
  const inputs = Object.fromEntries(NPC_FIELDS.map(([key]) => [key, areaInput(npc[key], 3, { maxLength: 20000 })]));
  const secrets = h("div", { class: "stack" }, ...npc.secrets.map(secretRow));
  const visible = h("input", { type: "checkbox", checked: Boolean(npc.visible) });
  const save = h("button", { class: "primary" }, "Сохранить персонажа");

  let picture; // undefined - не менять, null - убрать, Blob - новый портрет
  const portrait = h("div", { class: "portrait" }, avatar({ ...npc, name: npc.name ?? "?" }, "huge"));
  const file = h("input", {
    type: "file", accept: "image/png,image/jpeg,image/webp", hidden: true,
    onchange: () => file.files[0] && busy(choose, async () => {
      picture = await shrink(file.files[0]);
      portrait.replaceChildren(h("img", { class: "avatar huge", src: URL.createObjectURL(picture), alt: "" }));
      dirty = true;
    }),
  });
  const choose = h("button", { type: "button", onclick: () => file.click() }, "Выбрать портрет");

  let dirty = false;
  const read = () => ({
    name: name.value, role: role.value, public_desc: publicDesc.value, visible: visible.checked,
    ...Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value])),
    secrets: [...secrets.children].map((row) => row.read()),
  });

  const form = h("form", {
    class: "stack narrow",
    oninput: () => { dirty = true; },
    onsubmit: (event) => {
      event.preventDefault();
      busy(save, async () => {
        let id = npc.id;
        if (id) await api("PATCH", `/api/m/npcs/${id}`, read());
        else {
          id = (await api("POST", `/api/m/sessions/${sessionId}/npcs`, read())).id;
          npc.id = id; // если портрет не загрузится, повтор не создаст двойника
        }
        if (picture) await api("PUT", `/api/m/npcs/${id}/avatar`, picture);
        else if (picture === null) await api("DELETE", `/api/m/npcs/${id}/avatar`);
        dirty = false;
        toast("Персонаж сохранён.");
        location.hash = `#/s/${sessionId}`;
      });
    },
  },
  h("section", { class: "stack" },
    h("h2", {}, "Что видят игроки"),
    h("div", { class: "row" }, portrait, choose, file,
      npc.has_avatar && h("button", { class: "danger-text", type: "button", onclick: () => { picture = null; dirty = true; portrait.replaceChildren(avatar({ name: name.value }, "huge")); } }, "Убрать портрет")),
    field("Имя", name),
    field("Кто это", role, "Например: трактирщик в «Хромом грифоне»."),
    field("Внешность и первое впечатление", publicDesc),
    h("label", { class: "check" }, visible, h("span", {}, "Доступен игрокам прямо сейчас"))),
  h("section", { class: "stack" },
    h("h2", {}, "Что знаете только вы и ИИ"),
    ...NPC_FIELDS.map(([key, label, hint]) => field(label, inputs[key], hint))),
  h("section", { class: "stack" },
    h("h2", {}, "Секреты"),
    secrets,
    h("button", {
      type: "button",
      onclick: () => { const row = secretRow(); secrets.append(row); row.querySelector("textarea").focus(); dirty = true; },
    }, "Добавить секрет")),
  h("div", { class: "row between sticky" }, save,
    !isNew && h("div", { class: "row" },
      h("button", { type: "button", onclick: (event) => busy(event.target, () => exportNpc(npc)) }, "Скачать файл"),
      h("button", {
        class: "danger-text", type: "button",
        onclick: async (event) => {
          const button = event.target;
          if (await confirmDanger("Удалить персонажа?", `${npc.name} и все разговоры с ним сотрутся без возможности вернуть.`, "Удалить персонажа")) {
            await busy(button, async () => {
              await api("DELETE", `/api/m/npcs/${npc.id}`);
              dirty = false;
              location.hash = `#/s/${sessionId}`;
            });
          }
        },
      }, "Удалить"))));

  const leave = async (event) => {
    if (!dirty) return;
    event.preventDefault();
    if (await confirmDanger("Уйти без сохранения?", "Изменения в карточке персонажа пропадут.", "Уйти")) {
      dirty = false;
      location.hash = `#/s/${sessionId}`;
    }
  };
  const warn = (event) => { if (dirty) event.preventDefault(); };
  addEventListener("beforeunload", warn);

  root.append(
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: `#/s/${sessionId}`, "aria-label": "К персонажам партии", onclick: leave }, icon("back")),
      h("h1", {}, isNew ? "Новый персонаж" : npc.name)),
    h("main", { class: "page" }, form));
  return () => removeEventListener("beforeunload", warn);
}

// --- наблюдение за разговором ---
async function watchPage(root, sessionId, npcId, playerId) {
  const data = await api("GET", `/api/m/sessions/${sessionId}`);
  const npc = data.npcs.find((item) => item.id === npcId);
  const player = data.players.find((item) => item.id === playerId);
  if (!npc || !player) { location.hash = `#/s/${sessionId}/chats`; return undefined; }
  const path = `/api/m/chats/${npcId}/${playerId}`;

  const modes = {
    hint: ["Подсказать персонажу", "Игрок этого не увидит. Персонаж учтёт подсказку в следующем ответе: «проверка Убеждения успешна, расскажи про туннель»."],
    npc: ["Сказать за персонажа", "Игрок увидит это как обычную реплику персонажа."],
  };
  let mode = "hint";
  const note = h("p", { class: "hint" }, modes.hint[1]);
  const input = composer({
    label: "Текст мастера", placeholder: "Ваш текст",
    submit: async (text) => {
      await api("POST", path, { kind: mode, text });
      await feed.update();
    },
  });
  const switcher = h("div", { class: "segments", role: "radiogroup", "aria-label": "Как вмешаться" },
    ...Object.entries(modes).map(([key, [label, hint]]) => h("label", {},
      h("input", { type: "radio", name: "mode", checked: key === mode, onchange: () => { mode = key; note.textContent = hint; } }),
      h("span", {}, label))));
  const revealed = h("details", { class: "about", hidden: true });
  const feed = chatFeed({
    npc,
    names: { npc: npc.name, player: player.name },
    emptyText: "Разговор пуст.",
    load: (after) => api("GET", `${path}?after=${after}`),
    onData: (data) => {
      if (revealed.childElementCount && revealed.dataset.count === String(data.revealed.length)) return;
      revealed.dataset.count = data.revealed.length;
      revealed.hidden = !data.revealed.length;
      revealed.replaceChildren(h("summary", {}, `Раскрыто секретов: ${data.revealed.length}`), ...data.revealed.map((text) => h("p", {}, text)));
    },
  });
  root.append(h("div", { class: "chat" },
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: `#/s/${sessionId}/chats`, "aria-label": "К разговорам" }, icon("back")),
      avatar(npc),
      h("div", { class: "bar-title" }, h("h1", {}, npc.name), h("p", { class: "role-line" }, `говорит с: ${player.name}`)),
      h("button", {
        class: "danger-text", type: "button",
        onclick: async (event) => {
          const button = event.target;
          if (await confirmDanger("Очистить разговор?", "Переписка сотрётся и у игрока. Персонаж забудет этот разговор.", "Очистить разговор")) {
            await busy(button, async () => { await api("DELETE", path); await feed.update(); });
          }
        },
      }, "Очистить")),
    revealed, feed.element,
    h("div", { class: "master-tools" }, switcher, note, input.element)));
  return feed.stop;
}

// --- настройки ---
/** Пароль нужен, чтобы войти в мастерскую с телефона или другого компьютера. */
function passwordForm(has) {
  const password = h("input", { type: "password", autocomplete: "new-password", maxLength: 200, minLength: 6, required: true });
  const save = h("button", { class: "primary" }, has ? "Сменить пароль" : "Задать пароль");
  const change = async (value, message) => {
    localStorage.setItem(KEY, (await api("PUT", "/api/m/password", { password: value })).key);
    toast(message, "ok");
    dispatchEvent(new Event("hashchange"));
  };
  return h("form", {
    class: "stack panel",
    onsubmit: (event) => { event.preventDefault(); busy(save, () => change(password.value, "Пароль сохранён. Остальные устройства вышли из мастерской.")); },
  },
  h("h2", {}, "Пароль мастера"),
  h("p", { class: "hint" }, has
    ? "Пароль задан. С ним можно войти в мастерскую с любого устройства: на странице игры нажмите «Я мастер»."
    : "Пока пароля нет, в мастерскую пускает только это окно и ваша личная ссылка. Задайте пароль, чтобы входить с других устройств."),
  field(has ? "Новый пароль" : "Пароль", password, "Не короче шести знаков."),
  h("div", { class: "row between" }, save,
    has && h("button", { class: "danger-text", type: "button", onclick: (event) => busy(event.target, () => change("", "Вход по паролю выключен.")) }, "Убрать пароль")));
}

async function settingsPage(root) {
  const settings = await api("GET", "/api/m/settings");
  const { has_password: hasPassword } = await api("GET", "/api/m/state");
  const radio = (value) => h("input", { type: "radio", name: "provider", value, checked: settings.provider === value, onchange: toggle });
  const claude = radio("claude");
  const ollama = radio("ollama");
  const key = h("input", { type: "password", autocomplete: "off", maxLength: 400, placeholder: settings.has_claude_key ? "Ключ сохранён" : "sk-ant-…" });
  const url = h("input", { value: settings.ollama_url, maxLength: 200, inputMode: "url" });
  const model = h("input", { value: settings.ollama_model, maxLength: 200, list: "ollama-models", placeholder: "qwen3.5:9b" });
  const save = h("button", { class: "primary" }, "Сохранить и проверить");
  const result = h("div", { role: "status" });

  const claudeBox = h("div", { class: "stack" },
    field("Ключ API Claude", key, "Создаётся в консоли platform.claude.com и хранится только на этом компьютере. Оставьте поле пустым, чтобы не менять ключ."));
  const ollamaBox = h("div", { class: "stack" },
    field("Модель", model, settings.ollama_models.length
      ? `Установлены: ${settings.ollama_models.join(", ")}`
      : "Программа сама скачает и запустит модель, ход загрузки виден вверху."),
    h("datalist", { id: "ollama-models" }, ...settings.ollama_models.map((item) => h("option", { value: item }))),
    field("Адрес Ollama", url));
  function toggle() {
    claudeBox.hidden = !claude.checked;
    ollamaBox.hidden = !ollama.checked;
  }
  toggle();

  root.append(
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: "#/", "aria-label": "К списку партий" }, icon("back")), h("h1", {}, "Настройки")),
    h("main", { class: "page narrow stack" }, h("form", {
      class: "stack panel",
      onsubmit: (event) => {
        event.preventDefault();
        busy(save, async () => {
          result.replaceChildren();
          await api("PUT", "/api/m/settings", {
            provider: ollama.checked ? "ollama" : "claude", claude_key: key.value, ollama_url: url.value, ollama_model: model.value,
          });
          if (key.value) { key.value = ""; key.placeholder = "Ключ сохранён"; }
          result.replaceChildren(h("div", { class: "notice" }, "Сохранено. Спрашиваем у трактирщика Борина, как его зовут…"));
          const answer = await api("POST", "/api/m/settings/test").catch((error) => ({ ok: false, text: error.message }));
          result.replaceChildren(h("div", { class: `notice ${answer.ok ? "ok" : "error"}` },
            h("span", {}, answer.ok ? `Работает. Борин ответил: ${answer.text}` : answer.text)));
        });
      },
    },
    h("h2", {}, "Кто отвечает за персонажей"),
    h("label", { class: "check" }, claude, h("span", {}, "Claude Haiku через интернет", h("small", {}, "Нужен ключ API, оплата за использование. Компьютер может быть любым."))),
    h("label", { class: "check" }, ollama, h("span", {}, "Модель на этом компьютере через Ollama", h("small", {}, "Бесплатно и без интернета. Нужна хорошая видеокарта, ответы проще."))),
    claudeBox, ollamaBox, save, result), passwordForm(hasPassword)));
}

if (localStorage.getItem(KEY)) ai.begin();
router(app, [
  [/^\/s\/([\w-]+)\/npc\/([\w-]+)$/, npcPage],
  [/^\/s\/([\w-]+)\/chat\/([\w-]+)\/([\w-]+)$/, watchPage],
  [/^\/s\/([\w-]+)(?:\/(chats|players|party))?$/, sessionPage],
  [/^\/settings$/, settingsPage],
  [/^\/$/, homePage],
]);
