import { autoGrow, avatar, busy, chatFeed, composer, field, h, icon, makeApi, poll, router, toast } from "./common.js";

const TOKEN = "npc-player-token";
const app = document.getElementById("app");

// Ссылка для возврата от мастера: /#t=<токен>
const returning = location.hash.match(/^#t=([\w-]+)$/);
if (returning) {
  localStorage.setItem(TOKEN, returning[1]);
  history.replaceState(null, "", "/#/");
}

// Приглашение /?code=...: у одного игрока может быть несколько партий, вход в каждую хранится отдельно.
const invited = new URLSearchParams(location.search).get("code")?.toUpperCase();
if (invited) {
  const known = localStorage.getItem(`${TOKEN}:${invited}`);
  if (known) {
    localStorage.setItem(TOKEN, known);
    history.replaceState(null, "", "/#/");
  } else localStorage.removeItem(TOKEN);
}

const api = makeApi(() => localStorage.getItem(TOKEN), (error) => {
  const stale = localStorage.getItem(TOKEN);
  for (const key of Object.keys(localStorage)) if (localStorage.getItem(key) === stale) localStorage.removeItem(key);
  toast(error.message, "error");
  show();
});

function joinPage(root) {
  const code = h("input", {
    name: "code", required: true, maxLength: 6, autocomplete: "off", autocapitalize: "characters", spellcheck: "false",
    class: "code-input", value: new URLSearchParams(location.search).get("code") ?? "",
  });
  const name = h("input", { name: "name", required: true, maxLength: 40, autocomplete: "off" });
  const about = autoGrow(h("textarea", { name: "about", rows: 3, maxLength: 1000 }));
  const party = h("p", { class: "hint", role: "status" });
  const button = h("button", { class: "primary wide" }, "Войти в партию");

  async function preview() {
    party.textContent = "";
    if (code.value.trim().length !== 6) return;
    const asked = code.value;
    const found = await api("GET", `/api/join/${encodeURIComponent(asked.trim())}`).catch((error) => error);
    if (asked === code.value) party.textContent = found instanceof Error ? found.message : `Партия «${found.name}»`;
  }
  code.addEventListener("input", preview);
  preview();

  const taken = h("div", { role: "status" });
  let waiting;
  function enter(token) {
    localStorage.setItem(TOKEN, token);
    history.replaceState(null, "", "/#/");
    show();
  }
  function offerReturn() {
    taken.replaceChildren(h("div", { class: "notice" },
      h("span", {}, `Герой «${name.value.trim()}» уже есть в партии. Если это вы, мастер впустит вас обратно. Если нет, выберите другое имя.`),
      h("button", { type: "button", onclick: (event) => busy(event.target, askReturn) }, "Это я, попросить мастера")));
  }
  async function askReturn() {
    const { id } = await api("POST", "/api/return", { code: code.value, name: name.value });
    taken.replaceChildren(h("div", { class: "notice" }, "Просьба отправлена. Ждём, пока мастер вас впустит…"));
    waiting?.stop();
    waiting = poll(async () => {
      const answer = await api("GET", `/api/return/${id}`);
      if (answer.status === "waiting") return;
      waiting.stop();
      if (answer.status === "allowed") enter(answer.token);
      else taken.replaceChildren(h("div", { class: "notice error" }, "Мастер вас не впустил или просьба устарела. Спросите у него и попробуйте снова."));
    }, 2000);
  }

  root.append(h("main", { class: "page narrow" },
    h("h1", {}, "Поговорите с персонажами"),
    h("p", { class: "lead" }, "Введите код партии от мастера и назовите своего героя."),
    h("form", {
      class: "stack",
      onsubmit: (event) => {
        event.preventDefault();
        busy(button, async () => {
          waiting?.stop();
          taken.replaceChildren();
          try {
            enter((await api("POST", "/api/join", { code: code.value, name: name.value, about: about.value })).token);
          } catch (error) {
            if (!error.data?.taken) throw error;
            offerReturn();
          }
        });
      },
    },
    field("Код партии", code), party,
    field("Имя вашего героя", name),
    field("Что в нём видно со стороны (необязательно)", about, "Например: дворф-жрец в потёртой кольчуге, хромает. Персонажи будут это учитывать."),
    taken, button)));
  if (code.value) name.focus();
  else code.focus();
  return () => waiting?.stop();
}

function listPage(root) {
  const title = h("h1");
  const me = h("a", { class: "button", href: "#/me" });
  const pause = h("div", { class: "notice", hidden: true }, "Мастер поставил разговоры на паузу.");
  const list = h("div", { class: "cards" });
  root.append(
    h("header", { class: "bar" }, title, me),
    h("main", { class: "page" }, pause, list));

  let drawn = "";
  return poll(async () => {
    const state = await api("GET", "/api/p/state");
    localStorage.setItem(`${TOKEN}:${state.session.code}`, localStorage.getItem(TOKEN));
    const snapshot = JSON.stringify(state);
    if (snapshot === drawn) return;
    drawn = snapshot;
    title.textContent = state.session.name;
    me.textContent = state.me.name;
    pause.hidden = !state.session.paused;
    list.replaceChildren(...(state.npcs.length
      ? state.npcs.map((npc) => h("a", { class: "card npc-card", href: `#/npc/${npc.id}` },
        avatar(npc, "big"),
        h("div", { class: "card-text" },
          h("h2", {}, npc.name),
          npc.role && h("p", { class: "role" }, npc.role),
          h("p", { class: "preview" }, npc.last ? `${npc.last.kind === "player" ? "Вы: " : ""}${npc.last.text.replaceAll("*", "")}` : npc.public_desc))))
      : [h("p", { class: "empty" }, "Рядом пока никого. Персонажи появятся здесь, когда мастер их откроет.")]));
  }, 4000).stop;
}

async function chatPage(root, npcId) {
  const state = await api("GET", "/api/p/state");
  const npc = state.npcs.find((item) => item.id === npcId);
  if (!npc) {
    toast("Этого персонажа сейчас нет рядом.");
    location.hash = "#/";
    return undefined;
  }
  const pause = h("div", { class: "notice", hidden: true }, "Мастер поставил разговоры на паузу.");
  const input = composer({
    label: `Реплика для персонажа ${npc.name}`,
    placeholder: "Ваша реплика",
    submit: async (text) => {
      await api("POST", `/api/p/chats/${npcId}`, { text });
      await feed.update();
    },
  });
  const feed = chatFeed({
    names: { npc: npc.name, player: state.me.name },
    emptyText: `Начните разговор: ${npc.name} вас слушает. Действия можно писать в *звёздочках*.`,
    load: (after) => api("GET", `/api/p/chats/${npcId}?after=${after}`),
    retry: () => api("POST", `/api/p/chats/${npcId}/retry`),
    onData: (data) => {
      pause.hidden = !data.paused;
      input.setBlocked(data.paused || data.status === "thinking");
    },
  });
  root.append(h("div", { class: "chat" },
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: "#/", "aria-label": "К списку персонажей" }, icon("back")),
      avatar(npc),
      h("div", { class: "bar-title" }, h("h1", {}, npc.name), npc.role && h("p", { class: "role" }, npc.role))),
    npc.public_desc && h("details", { class: "about" }, h("summary", {}, "Как выглядит"), h("p", {}, npc.public_desc)),
    feed.element, pause, input.element));
  return feed.stop;
}

async function mePage(root) {
  const { me, session } = await api("GET", "/api/p/state");
  const about = autoGrow(h("textarea", { rows: 4, maxLength: 1000, value: me.about }));
  const button = h("button", { class: "primary" }, "Сохранить описание");
  root.append(
    h("header", { class: "bar" },
      h("a", { class: "icon-button", href: "#/", "aria-label": "К списку персонажей" }, icon("back")),
      h("h1", {}, me.name)),
    h("main", { class: "page narrow" },
      h("form", {
        class: "stack",
        onsubmit: (event) => {
          event.preventDefault();
          busy(button, async () => {
            await api("PATCH", "/api/p/me", { about: about.value });
            toast("Описание сохранено.");
          });
        },
      },
      h("p", { class: "lead" }, `Партия «${session.name}»`),
      field("Что в вашем герое видно со стороны", about, "Персонажи учитывают это в разговоре. Мастер тоже видит описание."),
      button)));
}

const show = router(app, [
  [/^\/npc\/([\w-]+)$/, (root, id) => (localStorage.getItem(TOKEN) ? chatPage(root, id) : joinPage(root))],
  [/^\/me$/, (root) => (localStorage.getItem(TOKEN) ? mePage(root) : joinPage(root))],
  [/^\/$/, (root) => (localStorage.getItem(TOKEN) ? listPage(root) : joinPage(root))],
]);
