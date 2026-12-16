(function () {
  "use strict";

  const cfg = window.MANAGE || {};
  const $ = (selector, root) => (root || document).querySelector(selector);
  const state = { profiles: [], tasks: {}, taskNames: {}, versions: [], maxUsers: 3 };
  const flow = { id: "", stage: "", phone: "", profile: "", cooldown: 0, timer: 0, busy: false };
  const notice = $("#notice");
  let noticeTimer = 0;

  function escapeHtml(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, ch => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[ch]);
  }

  function showNotice(message, kind) {
    notice.textContent = message;
    notice.dataset.kind = kind || "";
    notice.classList.add("visible");
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => notice.classList.remove("visible"), 3200);
  }

  function phoneStatus(message, kind) {
    const target = $("#phone-status");
    target.textContent = message || "";
    target.dataset.kind = kind || "";
  }

  async function api(path, method, data) {
    const headers = { Accept: "application/json" };
    if (data !== undefined) headers["Content-Type"] = "application/json";
    if (cfg.csrfToken) headers["X-CSRF-Token"] = cfg.csrfToken;
    let response;
    try {
      response = await fetch(path, {
        method: method || "GET", headers, credentials: "same-origin",
        cache: "no-store", body: typeof data === "string" ? data : JSON.stringify(data),
      });
    } catch (_error) {
      throw new Error("无法连接管理端，请检查网络后重试");
    }
    if (response.status === 401) {
      window.location.replace("/login");
      throw new Error("登录已失效，请重新登录");
    }
    let result;
    try { result = await response.json(); } catch (_error) { throw new Error("管理端返回了无法识别的结果"); }
    if (!response.ok || !result.ok) throw new Error(result.message || "操作没有完成");
    return result;
  }

  function versionKey(item) { return item.version + "|" + item.versioncode; }
  function versionLabel(item) { return item.version + " · " + item.versioncode; }

  function fillVersions(select, selected, includeBlank) {
    select.replaceChildren();
    if (includeBlank) {
      const option = document.createElement("option");
      option.value = ""; option.textContent = "暂不关联版本"; select.appendChild(option);
    }
    state.versions.forEach(item => {
      const option = document.createElement("option");
      option.value = versionKey(item); option.textContent = versionLabel(item);
      option.selected = selected === option.value;
      select.appendChild(option);
    });
  }

  function selectedVersion(value) {
    if (!value) return null;
    const item = state.versions.find(row => versionKey(row) === value);
    return item ? { version: item.version, versioncode: item.versioncode } : null;
  }

  function versionOptions(selected) {
    return state.versions.map(item =>
      '<option value="' + escapeHtml(versionKey(item)) + '" ' +
      (selected === versionKey(item) ? "selected" : "") + '>' +
      escapeHtml(versionLabel(item)) + "</option>"
    ).join("");
  }

  function renderProfiles() {
    const root = $("#profile-list");
    root.replaceChildren();
    $("#profile-count").textContent = state.profiles.length + " / " + state.maxUsers;
    if (!state.profiles.length) {
      const empty = document.createElement("p"); empty.className = "empty";
      empty.textContent = "还没有普通档案。添加名称和备注后，即可单独设置软件版本与任务开关。";
      root.appendChild(empty);
    }
    state.profiles.forEach(profile => {
      const card = document.createElement("article"); card.className = "profile-card";
      const tasks = state.tasks[profile.name] || state.taskNames;
      const version = profile.version ? profile.version.version + "|" + profile.version.versioncode : "";
      const taskHtml = Object.keys(state.taskNames).map(name =>
        '<label class="task-toggle"><input type="checkbox" data-task="' + escapeHtml(name) + '" ' +
        (tasks[name] ? "checked" : "") + '><span>' + escapeHtml(name) + '</span>' +
        '<span class="task-state">' + (tasks[name] ? "开启" : "关闭") + "</span></label>"
      ).join("");
      card.innerHTML =
        '<div class="profile-head"><div class="profile-title"><h3>' + escapeHtml(profile.name) + '</h3>' +
        '<p>' + escapeHtml(profile.note || "暂无备注") + '</p></div>' +
        '<div class="card-actions"><button class="btn danger" type="button" data-delete-profile>删除档案</button></div></div>' +
        '<div class="profile-fields"><label>普通备注<input data-note maxlength="500" value="' + escapeHtml(profile.note || "") + '"></label>' +
        '<label>软件版本<select data-version><option value="">暂不关联版本</option>' + versionOptions(version) + '</select></label>' +
        '<div class="version-summary"><span>已保存的版本</span><b>' + escapeHtml(profile.version ? versionLabel(profile.version) : "未关联软件版本") + '</b></div></div>' +
        '<div class="task-heading">任务开关 <span class="save-state" aria-live="polite">更改后自动保存</span></div>' +
        '<div class="task-grid">' + taskHtml + '</div>' +
        '<div class="card-actions"><button class="btn" type="button" data-save-profile>保存档案设置</button></div>';
      card.querySelector("[data-save-profile]").addEventListener("click", async event => {
        const button = event.currentTarget; button.disabled = true;
        try {
          await api("/api/manage/profiles/" + encodeURIComponent(profile.name), "PUT", {
            note: card.querySelector("[data-note]").value,
            version: selectedVersion(card.querySelector("[data-version]").value),
          });
          await refresh(); showNotice("档案设置已保存", "success");
          if (flow.profile === profile.name) resetFlow("档案设置已更新，请重新开始登录流程");
        } catch (error) { showNotice(error.message, "error"); button.disabled = false; }
      });
      card.querySelector("[data-delete-profile]").addEventListener("click", async event => {
        if (!window.confirm("删除档案“" + profile.name + "”？此操作不会影响登录资料或正在执行的任务。")) return;
        const button = event.currentTarget; button.disabled = true;
        try {
          await api("/api/manage/profiles/" + encodeURIComponent(profile.name), "DELETE");
          if (flow.profile === profile.name) resetFlow("档案已删除，登录流程已清除");
          await refresh(); showNotice("档案已删除", "success");
        } catch (error) { showNotice(error.message, "error"); button.disabled = false; }
      });
      card.querySelectorAll("[data-task]").forEach(input => {
        input.addEventListener("change", async () => {
          const task = input.dataset.task, original = input.checked;
          input.disabled = true;
          try {
            await api("/api/manage/profiles/" + encodeURIComponent(profile.name) + "/tasks", "PUT", {
              tasks: { [task]: original },
            });
            state.tasks[profile.name][task] = original;
            input.closest(".task-toggle").querySelector(".task-state").textContent = original ? "开启" : "关闭";
            card.querySelector(".save-state").textContent = "已保存";
          } catch (error) {
            input.checked = !original;
            card.querySelector(".save-state").textContent = error.message;
          } finally { input.disabled = false; }
        });
      });
      root.appendChild(card);
    });
    const create = $("#profile-create");
    create.hidden = state.profiles.length >= state.maxUsers;
    fillVersions($("#new-version"), "", true);
    renderPhoneProfiles();
  }

  function renderPhoneProfiles() {
    const select = $("#phone-profile"), previous = select.value;
    select.replaceChildren();
    const eligible = state.profiles.filter(item => item.version);
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = eligible.length ? "选择已关联版本的档案" : "先为档案关联软件版本";
    select.appendChild(placeholder);
    eligible.forEach(item => {
      const option = document.createElement("option"); option.value = item.name;
      option.textContent = item.name + " · " + versionLabel(item.version);
      select.appendChild(option);
    });
    if (eligible.some(item => item.name === previous)) select.value = previous;
    const unavailable = !state.loginAvailable || !eligible.length || flow.busy;
    select.disabled = unavailable;
    $("#phone-number").disabled = unavailable;
    $("#phone-code").disabled = unavailable || flow.stage !== "sent";
    $("#verify-code").disabled = $("#phone-code").disabled;
    const send = $("#send-code");
    send.disabled = unavailable || flow.cooldown > 0;
    if (!flow.busy && !flow.cooldown) {
      send.textContent = flow.stage === "captcha" ? "继续图形验证" : flow.stage === "sent" ? "重新发送" : "发送验证码";
    }
  }

  function renderVersions() {
    const root = $("#version-list"); root.replaceChildren();
    state.versions.forEach(item => {
      const row = document.createElement("div"); row.className = "version-row";
      const name = document.createElement("strong"); name.textContent = item.version;
      const code = document.createElement("span"); code.textContent = item.versioncode;
      const sdk = document.createElement("span"); sdk.className = "version-sdk"; sdk.textContent = "SDK " + item.sdkversion;
      const source = document.createElement("span"); source.className = "version-source";
      source.textContent = item.source === "builtin" ? "内置" : item.source === "override" ? "本地覆盖" : "本地新增";
      row.append(name, code, sdk, source);
      if (item.source !== "builtin") {
        const remove = document.createElement("button"); remove.className = "btn danger"; remove.type = "button";
        remove.textContent = "删除"; remove.setAttribute("aria-label", "删除版本 " + versionLabel(item));
        remove.addEventListener("click", async () => {
          if (!window.confirm("删除本地版本 " + versionLabel(item) + "？")) return;
          remove.disabled = true;
          try {
            await api("/api/manage/versions?version=" + encodeURIComponent(item.version) +
              "&versioncode=" + encodeURIComponent(item.versioncode), "DELETE");
            await refresh(); showNotice("本地版本已删除", "success");
          } catch (error) { showNotice(error.message, "error"); remove.disabled = false; }
        });
        row.appendChild(remove);
      } else {
        const fixed = document.createElement("span"); fixed.className = "version-source"; fixed.textContent = "—";
        row.appendChild(fixed);
      }
      root.appendChild(row);
    });
  }

  async function refresh() {
    const result = await api("/api/manage/state");
    state.profiles = result.data.profiles || [];
    state.tasks = result.data.tasks || {};
    state.taskNames = result.data.task_names || {};
    state.versions = result.data.versions || [];
    state.loginAvailable = !!result.data.login_available;
    state.maxUsers = result.data.max_users || 3;
    $("#service-state").textContent = result.data.scheduler ? "调度运行中" : "调度已关闭";
    $("#restore-panel").hidden = !result.data.can_restore;
    $("#simulation-export").hidden = !result.data.simulation_export;
    $("#phone-capability").textContent = state.loginAvailable ? "组件可用" : "依赖不可用";
    $("#phone-capability").dataset.kind = state.loginAvailable ? "ready" : "missing";
    if (!state.loginAvailable) phoneStatus("手机登录组件当前不可用。档案、版本与任务开关仍可使用。", "warning");
    renderProfiles(); renderVersions();
  }

  $("#profile-create").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = $("#create-profile"); button.disabled = true;
    try {
      await api("/api/manage/profiles", "POST", {
        name: $("#new-name").value.trim(), note: $("#new-note").value,
        version: selectedVersion($("#new-version").value),
      });
      form.reset(); await refresh(); showNotice("普通档案已创建", "success");
    } catch (error) { showNotice(error.message, "error"); }
    finally { button.disabled = false; }
  });

  $("#version-create").addEventListener("submit", async event => {
    event.preventDefault();
    const target = event.currentTarget;
    const button = target.querySelector("button"); button.disabled = true;
    const form = new FormData(target);
    try {
      await api("/api/manage/versions", "POST", {
        version: form.get("version").trim(), versioncode: form.get("versioncode").trim(),
        sdkversion: form.get("sdkversion").trim(),
      });
      target.reset(); await refresh(); showNotice("本地版本已保存", "success");
    } catch (error) { showNotice(error.message, "error"); }
    finally { button.disabled = false; }
  });

  function stopCooldown() {
    clearInterval(flow.timer); flow.timer = 0; flow.cooldown = 0;
    renderPhoneProfiles();
  }

  function resetFlow(message) {
    if (flow.id) api("/api/manage/phone/cancel", "POST", { flow_id: flow.id }).catch(() => {});
    flow.id = ""; flow.stage = ""; flow.phone = ""; flow.profile = ""; flow.busy = false;
    stopCooldown(); $("#phone-code").value = "";
    if (message) phoneStatus(message, "warning"); else phoneStatus("", "");
  }

  $("#phone-number").addEventListener("input", () => {
    if (flow.id && $("#phone-number").value.trim() !== flow.phone) resetFlow("手机号已变更，请重新发送验证码");
  });
  $("#phone-profile").addEventListener("change", () => {
    if (flow.id && $("#phone-profile").value !== flow.profile) resetFlow("档案已变更，请重新发送验证码");
  });

  function loadCaptcha() {
    if (typeof window.TencentCaptcha === "function") return Promise.resolve(true);
    return new Promise(resolve => {
      const script = document.createElement("script");
      const finish = () => {
        clearTimeout(timer);
        script.onload = script.onerror = null;
        script.remove();
        resolve(typeof window.TencentCaptcha === "function");
      };
      const timer = setTimeout(finish, 15000);
      script.src = "https://turing.captcha.qcloud.com/TJCaptcha.js";
      script.async = true;
      script.onload = script.onerror = finish;
      document.head.appendChild(script);
    });
  }

  async function solveCaptcha() {
    const loaded = await loadCaptcha();
    if (!loaded || typeof window.TencentCaptcha !== "function") {
      phoneStatus("图形验证组件无法加载，请检查网络后点击“继续图形验证”。", "error");
      return null;
    }
    return new Promise(resolve => {
      let settled = false;
      const finish = value => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (!value) phoneStatus("尚未完成图形验证，可点击“继续图形验证”重试。", "warning");
        resolve(value);
      };
      const timer = setTimeout(() => finish(null), 120000);
      try {
        const captcha = new window.TencentCaptcha("1600000770", result => {
          if (result && result.ret === 0 && result.randstr && result.ticket) {
            finish({ randstr: result.randstr, ticket: result.ticket });
          } else finish(null);
        }, { userLanguage: "zh-cn" });
        captcha.show();
      } catch (_error) { finish(null); }
    });
  }

  function startCooldown() {
    clearInterval(flow.timer);
    const readyAt = Date.now() + 60000;
    const tick = () => {
      flow.cooldown = Math.max(0, Math.ceil((readyAt - Date.now()) / 1000));
      if (!flow.cooldown) { stopCooldown(); return; }
      $("#send-code").textContent = "重新发送 · " + flow.cooldown + " 秒";
    };
    tick(); flow.timer = setInterval(tick, 1000);
  }

  $("#send-code").addEventListener("click", async () => {
    if (flow.busy || flow.cooldown > 0 || !state.loginAvailable) return;
    const profile = $("#phone-profile").value, phone = $("#phone-number").value.trim();
    if (!profile) { phoneStatus("请先选择一个关联了软件版本的档案。", "warning"); return; }
    if (!phone) { phoneStatus("请填写手机号。", "warning"); return; }
    flow.phone = phone; flow.profile = profile; flow.busy = true;
    renderPhoneProfiles();
    const button = $("#send-code");
    try {
      if (flow.stage !== "captcha") {
        button.textContent = "正在请求…";
        const result = await api("/api/manage/phone/send-code", "POST", { profile, phone });
        if (flow.profile !== profile) return;
        $("#phone-code").value = "";
        flow.id = result.data.flow_id;
        flow.stage = result.data.status === "captcha_required" ? "captcha" : "sent";
      }
      if (flow.stage === "captcha") {
        const pendingId = flow.id;
        button.textContent = "等待验证…";
        phoneStatus("请在弹窗中完成图形验证。", "warning");
        const challenge = await solveCaptcha();
        if (!challenge || flow.id !== pendingId) return;
        button.textContent = "验证中…";
        const result = await api("/api/manage/phone/send-code", "POST", {
          profile, phone, flow_id: pendingId, captcha: challenge,
        });
        if (flow.id !== pendingId) return;
        flow.id = result.data.flow_id;
        if (result.data.status !== "sent") {
          phoneStatus("仍需完成人工图形验证，请再次点击继续。", "warning"); return;
        }
        flow.stage = "sent";
      }
      startCooldown();
      phoneStatus("短信已发送，请输入收到的验证码。", "success");
    } catch (error) {
      if (/失效|过期|变更|未成功/.test(error.message)) resetFlow(error.message);
      else phoneStatus(error.message, "error");
    } finally { flow.busy = false; renderPhoneProfiles(); }
  });

  $("#phone-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (flow.busy) return;
    if (flow.stage !== "sent" || !flow.id) { phoneStatus("请先成功发送验证码。", "warning"); return; }
    const code = $("#phone-code").value.trim();
    if (!code) { phoneStatus("请填写短信验证码。", "warning"); return; }
    flow.busy = true; renderPhoneProfiles(); phoneStatus("正在验证登录…", "");
    try {
      await api("/api/manage/phone/verify", "POST", {
        profile: flow.profile, phone: flow.phone, flow_id: flow.id, code,
      });
      flow.id = ""; flow.stage = ""; flow.phone = ""; flow.profile = "";
      stopCooldown(); $("#phone-code").value = ""; $("#phone-number").value = "";
      phoneStatus("登录步骤已完成。临时会话与验证码未写入档案，任务执行仍由原版负责。", "success");
    } catch (error) {
      phoneStatus(error.message, "error");
      if (/失效|过期|次数过多|重新开始|变更/.test(error.message)) resetFlow(error.message);
    } finally { flow.busy = false; renderPhoneProfiles(); }
  });

  $("#export").addEventListener("click", async () => {
    try {
      const response = await fetch("/api/manage/export", {
        headers: { Accept: "application/json", "X-CSRF-Token": cfg.csrfToken || "" },
        credentials: "same-origin", cache: "no-store",
      });
      if (response.status === 401) {
        window.location.replace("/login");
        throw new Error("登录已失效，请重新登录");
      }
      if (!response.ok) throw new Error("档案导出失败，请重试");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a"); anchor.href = url;
      anchor.download = "qdjob-manage.json"; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showNotice("已导出普通档案与本地版本；不包含登录资料", "success");
    } catch (error) { showNotice(error.message, "error"); }
  });

  $("#restore").addEventListener("click", () => $("#backup-file").click());
  $("#backup-file").addEventListener("change", async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > 65536) { showNotice("备份文件不能超过 64 KiB", "error"); return; }
    if (!window.confirm("将备份中的档案、任务开关和版本恢复到当前空目录？")) return;
    $("#restore").disabled = true;
    try {
      // 原样发送，保留重复字段供服务端严格校验。
      const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
      const result = await api("/api/manage/restore", "POST", text);
      await refresh(); showNotice(result.message, "success");
    } catch (error) {
      showNotice(error instanceof TypeError ? "备份必须是 UTF-8 文本" : error.message, "error");
    } finally { $("#restore").disabled = false; }
  });

  $("#logout").addEventListener("click", async () => {
    try { await api("/api/auth/logout", "POST", {}); window.location.replace("/login"); }
    catch (error) { showNotice(error.message, "error"); }
  });

  refresh().catch(error => showNotice(error.message, "error"));
})();
