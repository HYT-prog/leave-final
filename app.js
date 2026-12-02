(function () {
  "use strict";

  // ---- 顶部提示自动消失 ----
  document.querySelectorAll("#toasts .toast").forEach(function (toast) {
    setTimeout(function () {
      toast.classList.add("hide");
      setTimeout(function () { toast.remove(); }, 350);
    }, 4500);
  });

  var form = document.getElementById("apply-form");
  if (!form) return;

  var body = document.getElementById("rows-body");
  var template = document.getElementById("row-template");
  var addBtn = document.getElementById("add-row");
  var summaryBox = document.getElementById("batch-summary");
  var quota = {};
  try { quota = JSON.parse(form.getAttribute("data-quota") || "{}"); } catch (e) { quota = {}; }
  var maxRows = parseInt(form.getAttribute("data-max") || "10", 10);

  function rows() {
    return Array.prototype.slice.call(body.querySelectorAll("tr.row"));
  }

  function daysOf(row) {
    var s = row.querySelector('input[name="start_date"]').value;
    var e = row.querySelector('input[name="end_date"]').value;
    var period = row.querySelector('select[name="period"]').value;
    if (!s || !e) return null;
    var a = Date.parse(s + "T00:00:00");
    var b = Date.parse(e + "T00:00:00");
    if (isNaN(a) || isNaN(b) || b < a) return null;
    var span = Math.round((b - a) / 86400000) + 1;
    return period === "全天" ? span : span * 0.5;
  }

  function fmt(n) {
    return (Math.round(n * 100) / 100).toString();
  }

  function refresh() {
    var totals = {};
    var invalid = false;

    rows().forEach(function (row) {
      var cell = row.querySelector(".days-cell");
      var d = daysOf(row);
      if (d === null) {
        cell.textContent = "—";
        cell.classList.remove("low-text");
        if (row.querySelector('input[name="start_date"]').value &&
            row.querySelector('input[name="end_date"]').value) invalid = true;
        return;
      }
      var type = row.querySelector('select[name="leave_type"]').value;
      var remaining = type && quota[type] ? Number(quota[type].remaining) : null;

      cell.textContent = fmt(d) + " 天";
      totals[type || "未选类型"] = (totals[type || "未选类型"] || 0) + d;

      if (remaining !== null && d > remaining + 1e-9) {
        cell.classList.add("low-text");
        cell.title = "单条已超过「" + type + "」剩余 " + fmt(remaining) + " 天";
      } else {
        cell.classList.remove("low-text");
        cell.title = "";
      }
    });

    var parts = Object.keys(totals).map(function (type) {
      var total = totals[type];
      var remaining = quota[type] ? Number(quota[type].remaining) : null;
      var over = remaining !== null && total > remaining + 1e-9;
      return '<span class="' + (over ? "low-text" : "") + '">' + type + " 合计 " +
        fmt(total) + " 天" + (remaining !== null ? "（剩余 " + fmt(remaining) + " 天）" : "") +
        (over ? " · 超出额度" : "") + "</span>";
    });

    if (!parts.length) {
      summaryBox.innerHTML = "";
    } else {
      summaryBox.innerHTML = "本批合计：" + parts.join("　｜　") +
        (invalid ? '　<span class="low-text">有日期填写有误</span>' : "");
    }

    addBtn.disabled = rows().length >= maxRows;
  }

  function bindRow(row) {
    row.querySelectorAll("input, select").forEach(function (el) {
      el.addEventListener("change", refresh);
      el.addEventListener("input", refresh);
    });
    var del = row.querySelector(".remove-row");
    if (del) {
      del.addEventListener("click", function () {
        if (rows().length === 1) {
          // 保留最后一行，只清空，避免提交空表单
          row.querySelectorAll("input, select").forEach(function (el) {
            if (el.name === "reason") el.value = "";
            if (el.type !== "date" && el.tagName === "SELECT") el.selectedIndex = 0;
          });
        } else {
          row.remove();
        }
        refresh();
      });
    }
  }

  rows().forEach(bindRow);

  addBtn.addEventListener("click", function () {
    if (rows().length >= maxRows) return;
    var node = template.content.firstElementChild.cloneNode(true);
    var today = new Date().toISOString().slice(0, 10);
    node.querySelector('input[name="start_date"]').value = today;
    node.querySelector('input[name="end_date"]').value = today;
    body.appendChild(node);
    bindRow(node);
    refresh();
  });

  refresh();
})();
