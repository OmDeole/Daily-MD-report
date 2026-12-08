/* eslint-disable @typescript-eslint/no-explicit-any */

declare global {
  interface Window {
    [key: string]: any;
  }
}

export async function bootDashboardEngine() {
  document.body.classList.add("light-mode");

  let DATA: any = null;
  let DEV_LIST: any[] = [];
  let CALLOUT_NOTES: any[] = [];
  let MANPOWER_ACTIONS: Record<string, { hr_status: string; supervisor_action: string }> = {};
  const CAL_MAP: Record<string, any> = {};

  const STATE: any = {
    activeTab: "daily-exec",
    rmpmSubtab: "crit",
    selectedDate: "",
    mf: "ALL",
    line: "ALL",
    targetSrc: "AUTO",
    planMode: "BOTH",
    scale: "M",
    graphUnit: "VAL",
    graphSeries: "BOTH",
    kpiHidden: false,
    partFilter: "ALL",
    redHighlighter: false,
    rmpmWeek: "ALL",
    deuUnit: "VAL",
    deuViewMode: "BOTH",
    plantChartMode: "CUMM",
    popoutUnit: "VAL",
    popoutCtx: null,
    mpDisplay: "BOTH",
    mpWatchlist: "CHRONIC",
    mpGraphVisible: true,
    mpYear: "",
    mpMonth: "",
    sort: {
      qty: { col: "tot_month_plan_q", dir: "desc" },
      val: { col: "tot_month_plan_v", dir: "desc" },
      parts: { col: "delta_cumm_q", dir: "asc" },
      m4: { col: "delta_v", dir: "asc" },
    },
  };

  function normalizeMFShortJS(mfName: any): string {
    const up = String(mfName || "").trim().toUpperCase();
    if (up === "MF1" || up === "M1" || up === "MINI FACTORY 1") return "M1";
    if (up === "MF2" || up === "M2" || up === "MINI FACTORY 2") return "M2";
    if (up === "MF3" || up === "M3" || up === "MINI FACTORY 3") return "M3";
    if (up.includes("MACHINING") || up === "M/C") return "M/C";
    return up;
  }

  function matchesMFAndLine(mfVal: any, lineVal: any): boolean {
    if (STATE.mf !== "ALL") {
      if (String(mfVal || "").trim() !== STATE.mf && normalizeMFShortJS(mfVal) !== normalizeMFShortJS(STATE.mf)) {
        return false;
      }
    }
    if (STATE.line !== "ALL") {
      if (String(lineVal || "").trim().toLowerCase() !== STATE.line.toLowerCase()) {
        return false;
      }
    }
    return true;
  }

  function isMachiningMF(mf: any): boolean {
    return String(mf || "").trim().toLowerCase().includes("machining") || String(mf || "").trim().toUpperCase() === "M/C";
  }

  function getPlanActualColor(act: any, plan: any): string {
    const a = Number(act || 0);
    const p = Number(plan || 0);
    if (p <= 0) return a > 0 ? "var(--green)" : "var(--text-muted)";
    if (a >= p) return "var(--green)";
    if (a >= p * 0.7) return "var(--amber)";
    return "var(--red)";
  }

  function getPlanActualBadgeClass(act: any, plan: any): string {
    const a = Number(act || 0);
    const p = Number(plan || 0);
    if (p <= 0) return a > 0 ? "green" : "blue";
    if (a >= p) return "green";
    if (a >= p * 0.7) return "amber";
    return "red";
  }

  function fmtQty(n: any): string {
    const v = Number(n || 0);
    return v.toLocaleString("en-IN", { maximumFractionDigits: 0 });
  }

  function fmtDec(n: any): string {
    const v = Number(n || 0);
    return v.toLocaleString("en-IN", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  }

  function fmtVal(n: any): string {
    const v = Number(n || 0);
    const sc = STATE.scale;
    if (sc === "M") return (v / 1e6).toFixed(2) + " mINR";
    if (sc === "CR") return "₹" + (v / 1e7).toFixed(2) + " Cr";
    if (sc === "L") return "₹" + (v / 1e5).toFixed(2) + " L";
    return "₹" + v.toLocaleString("en-IN", { maximumFractionDigits: 0 });
  }

  function fmtValShort(n: any): string {
    const v = Number(n || 0);
    const sc = STATE.scale;
    if (sc === "M") return (v / 1e6).toFixed(2);
    if (sc === "CR") return (v / 1e7).toFixed(2);
    if (sc === "L") return (v / 1e5).toFixed(2);
    return Math.round(v).toLocaleString("en-IN");
  }

  function scaleUnitLabel(): string {
    if (STATE.scale === "M") return "mINR";
    if (STATE.scale === "CR") return "Cr INR";
    if (STATE.scale === "L") return "Lakhs INR";
    return "INR";
  }

  function computeNiceAxis(rawMax: number, numIntervals = 5) {
    if (!rawMax || rawMax <= 0) {
      return { axisMax: 25, step: 5 };
    }
    const rawStep = rawMax / numIntervals;
    if (rawStep <= 5) {
      return { axisMax: 5 * numIntervals, step: 5 };
    }
    const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const norm = rawStep / mag;
    let niceNorm: number;
    if (norm <= 1.0) niceNorm = 1.0;
    else if (norm <= 1.5) niceNorm = 1.5;
    else if (norm <= 2.0) niceNorm = 2.0;
    else if (norm <= 2.5) niceNorm = 2.5;
    else if (norm <= 3.0) niceNorm = 3.0;
    else if (norm <= 4.0) niceNorm = 4.0;
    else if (norm <= 5.0) niceNorm = 5.0;
    else if (norm <= 6.0) niceNorm = 6.0;
    else if (norm <= 7.5) niceNorm = 7.5;
    else if (norm <= 8.0) niceNorm = 8.0;
    else niceNorm = 10.0;

    let step = Math.ceil(niceNorm * mag);
    if (step % 5 !== 0) {
      step = Math.ceil(step / 5) * 5;
    }
    return { axisMax: step * numIntervals, step };
  }

  function fmtAxisTick(val: number): string {
    return Math.round(val).toLocaleString("en-IN");
  }

  function escHtml(str: any): string {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toggleKPIRibbon() {
    STATE.kpiHidden = !STATE.kpiHidden;
    const box = document.getElementById("kpi-ribbon-box");
    const btn = document.getElementById("btn-kpi-toggle");
    if (box) box.classList.toggle("hidden-kpi", STATE.kpiHidden);
    const mpKpi = document.getElementById("mp-kpi-ribbon");
    if (mpKpi) mpKpi.classList.toggle("hidden-kpi", STATE.kpiHidden);
    if (btn) btn.textContent = STATE.kpiHidden ? "👁️ Show KPIs" : "👁️ Hide KPIs";
    setTimeout(() => drawProductionComboChart(), 40);
  }

  function computeMetricsForSelectedDate() {
    if (!DATA || !DATA.meta) {
      return {
        selDate: "",
        displayDate: "--",
        totWorkDays: 25,
        elapsedWorkDays: 1,
        remainingWorkDays: 0,
        prorataPct: "100.0",
        parts: [],
      };
    }
    const selDate = STATE.selectedDate;
    const totWorkDays = Math.max(1, Number(DATA.meta.total_working_days || 25));
    const calEntry = CAL_MAP[selDate];

    let elapsedWorkDays = totWorkDays;
    let isSelWorking = 1;
    let displayDate = selDate || "Current Period";
    if (calEntry) {
      elapsedWorkDays = Math.max(1, Number(calEntry.cum_work_days || 1));
      isSelWorking = Number(calEntry.is_working || 0);
      displayDate = calEntry.display || selDate;
    } else if (selDate) {
      const dt = new Date(selDate);
      if (!isNaN(dt.getTime())) {
        elapsedWorkDays = Math.max(1, Math.min(totWorkDays, dt.getDate()));
      }
    }

    const remainingWorkDays = Math.max(0, totWorkDays - elapsedWorkDays);
    const prorataFactor = elapsedWorkDays / totWorkDays;

    const daySchedPlanByPart: Record<string, number> = {};
    const dayActByPart: Record<string, number> = {};
    const cummSchedPlanByPart: Record<string, number> = {};
    const cummActByPart: Record<string, number> = {};

    const getEvPlan = (ev: any) => {
      if (STATE.targetSrc === "CRM") return Number(ev.crm_plan_q || 0);
      if (STATE.targetSrc === "SHEET") return Number(ev.sheet_plan_q || 0);
      return Number(ev.plan_q || 0);
    };

    (DATA.daily_events || []).forEach((ev: any) => {
      if (selDate && ev.date > selDate) return;
      const pVal = getEvPlan(ev);
      cummSchedPlanByPart[ev.part] = (cummSchedPlanByPart[ev.part] || 0) + pVal;
      cummActByPart[ev.part] = (cummActByPart[ev.part] || 0) + ev.act_q;

      if (ev.date === selDate) {
        daySchedPlanByPart[ev.part] = (daySchedPlanByPart[ev.part] || 0) + pVal;
        dayActByPart[ev.part] = (dayActByPart[ev.part] || 0) + ev.act_q;
      }
    });

    const parts = (DATA.products || []).map((p: any) => {
      const partDevs = DEV_LIST.filter(d => d.Key === p.key);
      const uPrice = p.unit_price;
      const isMach = isMachiningMF(p.mf);

      const prorataQ = p.tot_month_plan_q * prorataFactor;
      const dailyProrataQ = isSelWorking ? (p.tot_month_plan_q / totWorkDays) : 0;

      const dayPlanQ = isMach ? dailyProrataQ : (daySchedPlanByPart[p.part] || 0);
      const cummPlanQ = isMach ? prorataQ : (cummSchedPlanByPart[p.part] || 0);

      const dayActQ = dayActByPart[p.part] || 0;
      const cummActQ = cummActByPart[p.part] || 0;

      const dayPlanV = dayPlanQ * uPrice;
      const dayActV = dayActQ * uPrice;
      const cummPlanV = cummPlanQ * uPrice;
      const cummActV = cummActQ * uPrice;
      const prorataV = prorataQ * uPrice;

      const useProrata = STATE.planMode === "PRORATA" || isMach;
      const refCummQ = useProrata ? prorataQ : cummPlanQ;
      const refCummV = useProrata ? prorataV : cummPlanV;

      const deltaDayQ = dayActQ - dayPlanQ;
      const deltaDayV = dayActV - dayPlanV;
      const deltaCummQ = cummActQ - refCummQ;
      const deltaCummV = cummActV - refCummV;

      const achCummPct = refCummQ > 0 ? (cummActQ / refCummQ * 100) : (cummActQ > 0 ? 100 : 0);

      const curRateQ = cummActQ / elapsedWorkDays;
      const curRateV = curRateQ * uPrice;
      const pendingQ = Math.max(0, p.tot_month_plan_q - cummActQ);
      const askRateQ = remainingWorkDays > 0 ? (pendingQ / remainingWorkDays) : pendingQ;
      const askRateV = askRateQ * uPrice;

      return {
        ...p,
        is_machining: isMach,
        day_plan_q: dayPlanQ,
        day_plan_v: dayPlanV,
        day_act_q: dayActQ,
        day_act_v: dayActV,
        delta_day_q: deltaDayQ,
        delta_day_v: deltaDayV,
        cumm_plan_q: cummPlanQ,
        cumm_plan_v: cummPlanV,
        prorata_q: prorataQ,
        prorata_v: prorataV,
        cumm_act_q: cummActQ,
        cumm_act_v: cummActV,
        delta_cumm_q: deltaCummQ,
        delta_cumm_v: deltaCummV,
        ach_cumm_pct: achCummPct,
        cur_rate_q: curRateQ,
        cur_rate_v: curRateV,
        ask_rate_q: askRateQ,
        ask_rate_v: askRateV,
        devs: partDevs,
      };
    });

    return {
      selDate,
      displayDate,
      totWorkDays,
      elapsedWorkDays,
      remainingWorkDays,
      prorataPct: (prorataFactor * 100).toFixed(1),
      parts,
    };
  }

  function downloadMDSnapshotImage() {
    const snap = computeMetricsForSelectedDate();
    const filteredParts = snap.parts.filter((r: any) => matchesMFAndLine(r.mf, r.line));
    const svgEl = document.querySelector("#chart-prod-combo svg") as SVGElement | null;
    if (!svgEl) return;

    let dayPlanQ = 0, dayPlanV = 0, dayActQ = 0, dayActV = 0;
    let cummPlanQ = 0, cummPlanV = 0, cummActQ = 0, cummActV = 0;
    let prorataQ = 0, monthPlanQ = 0;

    const mfMap: Record<string, any> = {};
    filteredParts.forEach((r: any) => {
      dayPlanQ += r.day_plan_q; dayPlanV += r.day_plan_v;
      dayActQ += r.day_act_q;   dayActV += r.day_act_v;
      cummPlanQ += r.cumm_plan_q; cummPlanV += r.cumm_plan_v;
      cummActQ += r.cumm_act_q;   cummActV += r.cumm_act_v;
      prorataQ += r.prorata_q;
      monthPlanQ += r.tot_month_plan_q;

      if (!mfMap[r.mf]) {
        mfMap[r.mf] = {
          mf: r.mf, is_mach: r.is_machining,
          month_q: 0, day_p_q: 0, day_a_q: 0, cumm_p_q: 0, pro_q: 0, cumm_a_q: 0, delta_q: 0,
          month_v: 0, day_p_v: 0, day_a_v: 0, cumm_p_v: 0, pro_v: 0, cumm_a_v: 0, delta_v: 0,
        };
      }
      const g = mfMap[r.mf];
      g.month_q += r.tot_month_plan_q; g.day_p_q += r.day_plan_q; g.day_a_q += r.day_act_q;
      g.cumm_p_q += r.cumm_plan_q; g.pro_q += r.prorata_q; g.cumm_a_q += r.cumm_act_q; g.delta_q += r.delta_cumm_q;
      g.month_v += r.tot_month_plan_v; g.day_p_v += r.day_plan_v; g.day_a_v += r.day_act_v;
      g.cumm_p_v += r.cumm_plan_v; g.pro_v += r.prorata_v; g.cumm_a_v += r.cumm_act_v; g.delta_v += r.delta_cumm_v;
    });

    const mfRows = Object.values(mfMap);
    const valRows = mfRows.filter((g: any) => !g.is_mach);

    const active4M = (DEV_LIST || []).filter(d => {
      const mfName = String(d["Mini Factory"] || "").trim();
      if (!mfName || ["YES", "NO", "UNMAPPED", "UNMAPPED MF"].includes(mfName.toUpperCase())) return false;
      if (STATE.mf !== "ALL" && mfName !== STATE.mf) return false;
      return Boolean(d["Issues"] || d["Action Taken"] || d["4M Category"] || d["Responsible"]);
    });

    function wrapCanvasText(ctx: CanvasRenderingContext2D, text: string, maxW: number) {
      const words = String(text || "--").split(/\s+/);
      const lines: string[] = [];
      let cur = "";
      words.forEach(w => {
        const test = cur ? cur + " " + w : w;
        if (ctx.measureText(test).width > maxW && cur) {
          lines.push(cur);
          cur = w;
        } else {
          cur = test;
        }
      });
      if (cur) lines.push(cur);
      return lines.length ? lines : ["--"];
    }

    const W = 2000;
    const chartBoxW = W - 48;
    const chartBoxH = 390;
    const origW = Number(svgEl.getAttribute("width")) || svgEl.clientWidth || 1300;
    const origH = Number(svgEl.getAttribute("height")) || svgEl.clientHeight || 310;

    const cloneSvg = svgEl.cloneNode(true) as SVGElement;
    cloneSvg.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    cloneSvg.setAttribute("viewBox", `0 0 ${origW} ${origH}`);
    cloneSvg.setAttribute("width", String(chartBoxW * 4));
    cloneSvg.setAttribute("height", String(chartBoxH * 4));
    cloneSvg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    cloneSvg.style.fontFamily = "Arial, Helvetica, sans-serif";

    const svgMarkup = new XMLSerializer().serializeToString(cloneSvg)
      .replace(/var\(--text-main\)/g, "#0f172a")
      .replace(/var\(--text-muted\)/g, "#334155")
      .replace(/var\(--border\)/g, "#cbd5e1")
      .replace(/var\(--bg-panel\)/g, "#ffffff")
      .replace(/var\(--bg-card\)/g, "#f8fafc");

    const svgBlob = new Blob([svgMarkup], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(svgBlob);
    const img = new Image();

    img.onload = function () {
      const dpr = 4;
      const measureCanvas = document.createElement("canvas");
      const mCtx = measureCanvas.getContext("2d")!;
      mCtx.font = "12.5px Arial, sans-serif";

      const m4LayoutRows = active4M.map(d => {
        const mfTitle = d["Product Number"] && d["Product Number"] !== "ALL"
          ? `${d["Mini Factory"]} (${d["Product Number"]})`
          : d["Mini Factory"];
        const issLines = wrapCanvasText(mCtx, d["Issues"] || "--", 440);
        const actLines = wrapCanvasText(mCtx, d["Action Taken"] || "--", 520);
        const lineCount = Math.max(issLines.length, actLines.length, 1);
        const rowH = Math.max(32, lineCount * 17 + 14);
        return {
          mfTitle,
          cat: d["4M Category"] || "--",
          issLines,
          actLines,
          resp: d["Responsible"] || "--",
          target: d["Target Date"] || "--",
          rec: d["Recoverable"] || "--",
          esc: d["Escalation"] || "None",
          rowH,
        };
      });

      const tableRowsH = Math.max(mfRows.length, valRows.length) * 30 + 92;
      const m4SectionH = m4LayoutRows.length > 0
        ? (62 + m4LayoutRows.reduce((s, r) => s + r.rowH, 0))
        : 88;

      const chartY = 76;
      const tblY = chartY + chartBoxH + 14;
      const H = tblY + tableRowsH + m4SectionH + 24;

      const canvas = document.createElement("canvas");
      canvas.width = W * dpr;
      canvas.height = H * dpr;
      const ctx = canvas.getContext("2d")!;
      ctx.scale(dpr, dpr);
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";

      ctx.fillStyle = "#f1f5f9";
      ctx.fillRect(0, 0, W, H);

      ctx.fillStyle = "#17365d";
      ctx.fillRect(0, 0, W, 62);
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 23px Arial, sans-serif";
      ctx.fillText("EXECUTIVE PRODUCTION SUMMARY", 24, 30);
      ctx.font = "13.5px Arial, sans-serif";
      ctx.fillStyle = "#cbd5e1";
      ctx.fillText(
        `Date: ${snap.displayDate}   |   MF: ${STATE.mf}   |   Line: ${STATE.line}   |   Working: ${snap.elapsedWorkDays}/${snap.totWorkDays} (${snap.prorataPct}% Prorata)   |   Remaining: ${snap.remainingWorkDays}`,
        24, 51
      );

      ctx.fillStyle = "#ffffff";
      ctx.fillRect(24, chartY, chartBoxW, chartBoxH);
      ctx.strokeStyle = "#cbd5e1";
      ctx.strokeRect(24, chartY, chartBoxW, chartBoxH);
      ctx.drawImage(img, 24, chartY, chartBoxW, chartBoxH);

      const halfW = (W - 60) / 2;
      const refCummQ = STATE.planMode === "PRORATA" ? prorataQ : cummPlanQ;
      const cummAch = refCummQ > 0 ? (cummActQ / refCummQ * 100).toFixed(1) + "%" : "100%";

      function drawMiniTable(startX: number, title: string, bannerColor: string, headers: string[], rowsData: any[][], totalsData: any[]) {
        ctx.fillStyle = bannerColor;
        ctx.fillRect(startX, tblY, halfW, 28);
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 13px Arial, sans-serif";
        ctx.fillText(title, startX + 12, tblY + 19);

        const colW = halfW / headers.length;
        const hdrY = tblY + 28;
        ctx.fillStyle = "#e2e8f0";
        ctx.fillRect(startX, hdrY, halfW, 27);
        ctx.fillStyle = "#0f172a";
        ctx.font = "bold 12px Arial, sans-serif";
        headers.forEach((h, i) => {
          ctx.textAlign = i === 0 ? "left" : "right";
          ctx.fillText(h, i === 0 ? startX + 10 : startX + (i + 1) * colW - 10, hdrY + 18);
        });

        let ry = hdrY + 27;
        rowsData.forEach((rArr, rIdx) => {
          ctx.fillStyle = rIdx % 2 === 0 ? "#ffffff" : "#f8fafc";
          ctx.fillRect(startX, ry, halfW, 28);
          ctx.strokeStyle = "#e2e8f0";
          ctx.strokeRect(startX, ry, halfW, 28);
          rArr.forEach((val, i) => {
            ctx.textAlign = i === 0 ? "left" : "right";
            ctx.font = (i === 0 || i >= headers.length - 3) ? "bold 12px Arial, sans-serif" : "12px Arial, sans-serif";
            if (String(val).startsWith("+")) ctx.fillStyle = "#059669";
            else if (String(val).startsWith("-")) ctx.fillStyle = "#dc2626";
            else ctx.fillStyle = "#0f172a";
            ctx.fillText(String(val), i === 0 ? startX + 10 : startX + (i + 1) * colW - 10, ry + 19);
          });
          ry += 28;
        });

        ctx.fillStyle = "#e2e8f0";
        ctx.fillRect(startX, ry, halfW, 29);
        ctx.fillStyle = "#0f172a";
        ctx.font = "bold 12.5px Arial, sans-serif";
        totalsData.forEach((val, i) => {
          ctx.textAlign = i === 0 ? "left" : "right";
          ctx.fillText(String(val), i === 0 ? startX + 10 : startX + (i + 1) * colW - 10, ry + 20);
        });
        ctx.textAlign = "left";
      }

      const qHeaders = ["Mini Factory", "Month Plan", "Date Plan", "Date Act", "Cumm Plan", "Cumm Act", "Delta", "Ach %"];
      const qRows = mfRows.map((g: any) => {
        const ref = (STATE.planMode === "PRORATA" || g.is_mach) ? g.pro_q : g.cumm_p_q;
        const ach = ref > 0 ? (g.cumm_a_q / ref * 100).toFixed(1) + "%" : "100%";
        return [
          g.mf, fmtQty(g.month_q), fmtQty(g.day_p_q), fmtQty(g.day_a_q),
          fmtQty(g.cumm_p_q), fmtQty(g.cumm_a_q), (g.delta_q >= 0 ? "+" : "") + fmtQty(g.delta_q), ach,
        ];
      });
      const tDQ = mfRows.reduce((a: number, b: any) => a + b.delta_q, 0);
      const qTotals = [
        "TOTAL", fmtQty(monthPlanQ), fmtQty(dayPlanQ), fmtQty(dayActQ),
        fmtQty(cummPlanQ), fmtQty(cummActQ), (tDQ >= 0 ? "+" : "") + fmtQty(tDQ), cummAch,
      ];
      drawMiniTable(24, "PART A — QUANTITY SUMMARY (Nos)", "#17365d", qHeaders, qRows, qTotals);

      const vHeaders = ["Mini Factory", "Month Val", "Date Plan", "Date Act", "Cumm Plan", "Cumm Act", "Delta Val", "Ach %"];
      const vRows = valRows.map((g: any) => {
        const ref = STATE.planMode === "PRORATA" ? g.pro_v : g.cumm_p_v;
        const ach = ref > 0 ? (g.cumm_a_v / ref * 100).toFixed(1) + "%" : "100%";
        return [
          g.mf, fmtValShort(g.month_v), fmtValShort(g.day_p_v), fmtValShort(g.day_a_v),
          fmtValShort(g.cumm_p_v), fmtValShort(g.cumm_a_v), (g.delta_v >= 0 ? "+" : "") + fmtValShort(g.delta_v), ach,
        ];
      });
      const tMV = valRows.reduce((a: number, b: any) => a + b.month_v, 0);
      const tDPV = valRows.reduce((a: number, b: any) => a + b.day_p_v, 0);
      const tDAV = valRows.reduce((a: number, b: any) => a + b.day_a_v, 0);
      const tCPV = valRows.reduce((a: number, b: any) => a + b.cumm_p_v, 0);
      const tCAV = valRows.reduce((a: number, b: any) => a + b.cumm_a_v, 0);
      const tDV = valRows.reduce((a: number, b: any) => a + b.delta_v, 0);
      const vAch = tCPV > 0 ? (tCAV / tCPV * 100).toFixed(1) + "%" : "100%";
      const vTotals = [
        `TOTAL (${scaleUnitLabel()})`, fmtValShort(tMV), fmtValShort(tDPV), fmtValShort(tDAV),
        fmtValShort(tCPV), fmtValShort(tCAV), (tDV >= 0 ? "+" : "") + fmtValShort(tDV), vAch,
      ];
      drawMiniTable(24 + halfW + 12, `PART B — VALUE SUMMARY (${scaleUnitLabel()} — Excl. Machining)`, "#065f46", vHeaders, vRows, vTotals);

      let y4 = tblY + tableRowsH + 8;
      const fullW = W - 48;
      ctx.fillStyle = "#1e293b";
      ctx.fillRect(24, y4, fullW, 28);
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 13px Arial, sans-serif";
      ctx.fillText("MINI FACTORY 4M DEVIATION, ROOT CAUSE, ACTION PLAN & ESCALATION", 36, y4 + 19);
      y4 += 28;

      const m4Cols = [
        { lbl: "Mini Factory", x: 24 },
        { lbl: "4M", x: 215 },
        { lbl: "Issues (Root Cause)", x: 325 },
        { lbl: "Action Taken / Recovery Plan", x: 785 },
        { lbl: "Responsible", x: 1325 },
        { lbl: "Target Date", x: 1525 },
        { lbl: "Rec.", x: 1665 },
        { lbl: "Escalation", x: 1765 },
      ];

      ctx.fillStyle = "#e2e8f0";
      ctx.fillRect(24, y4, fullW, 27);
      ctx.fillStyle = "#0f172a";
      ctx.font = "bold 12px Arial, sans-serif";
      m4Cols.forEach(c => {
        ctx.fillText(c.lbl, c.x + 10, y4 + 18);
      });
      y4 += 27;

      if (m4LayoutRows.length === 0) {
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(24, y4, fullW, 30);
        ctx.strokeStyle = "#cbd5e1";
        ctx.strokeRect(24, y4, fullW, 30);
        ctx.fillStyle = "#475569";
        ctx.font = "12.5px Arial, sans-serif";
        ctx.fillText("No 4M deviations logged for the selected date / Mini Factory scope.", 36, y4 + 20);
      } else {
        m4LayoutRows.forEach((row, idx) => {
          ctx.fillStyle = idx % 2 === 0 ? "#ffffff" : "#f8fafc";
          ctx.fillRect(24, y4, fullW, row.rowH);
          ctx.strokeStyle = "#cbd5e1";
          ctx.strokeRect(24, y4, fullW, row.rowH);

          ctx.fillStyle = "#0f172a";
          ctx.font = "bold 12.5px Arial, sans-serif";
          ctx.fillText(row.mfTitle, m4Cols[0].x + 10, y4 + 20);

          ctx.fillStyle = row.cat === "Machine" ? "#dc2626" : (row.cat === "Material" ? "#d97706" : "#2563eb");
          ctx.fillText(row.cat, m4Cols[1].x + 10, y4 + 20);

          ctx.fillStyle = "#0f172a";
          ctx.font = "12.5px Arial, sans-serif";
          row.issLines.forEach((ln, li) => {
            ctx.fillText(ln, m4Cols[2].x + 10, y4 + 19 + li * 17);
          });
          row.actLines.forEach((ln, li) => {
            ctx.fillText(ln, m4Cols[3].x + 10, y4 + 19 + li * 17);
          });

          ctx.fillText(row.resp, m4Cols[4].x + 10, y4 + 20);
          ctx.fillText(row.target, m4Cols[5].x + 10, y4 + 20);

          ctx.font = "bold 12.5px Arial, sans-serif";
          ctx.fillStyle = row.rec === "No" ? "#dc2626" : "#059669";
          ctx.fillText(row.rec, m4Cols[6].x + 10, y4 + 20);

          ctx.fillStyle = (row.esc && row.esc !== "None") ? "#dc2626" : "#475569";
          ctx.fillText(row.esc, m4Cols[7].x + 10, y4 + 20);

          y4 += row.rowH;
        });
      }

      URL.revokeObjectURL(url);
      const a = document.createElement("a");
      a.download = `Executive_Summary_MD_${snap.selDate || "Report"}.png`;
      a.href = canvas.toDataURL("image/png");
      a.click();
    };
    img.src = url;
  }

  function syncPopoutUnitButtons() {
    const bV = document.getElementById("btn-pop-val");
    const bQ = document.getElementById("btn-pop-qty");
    if (bV) bV.classList.toggle("active", STATE.popoutUnit === "VAL");
    if (bQ) bQ.classList.toggle("active", STATE.popoutUnit === "QTY");
  }

  function setPopoutUnit(u: string) {
    STATE.popoutUnit = u;
    syncPopoutUnitButtons();
    const ctx = STATE.popoutCtx;
    if (!ctx) return;

    if (ctx.type === "MF") {
      openMFProductPopout(ctx.mfCode, ctx.titleLabel);
    } else if (ctx.type === "DATE_MAT") {
      openDateMaterialPopout(ctx.dateStr);
    } else if (ctx.type === "TABLE") {
      let targetId = ctx.tableId;
      let targetTitle = ctx.title;
      if (targetId === "tbl-exec-qty" && u === "VAL") {
        targetId = "tbl-exec-val";
        targetTitle = "Mini Factory Production Matrix — Value (Price.xlsx)";
      } else if (targetId === "tbl-exec-val" && u === "QTY") {
        targetId = "tbl-exec-qty";
        targetTitle = "Mini Factory Production Matrix — Quantity (Nos)";
      } else if (["tbl-deu-plant", "tbl-deu-week", "tbl-deu-mf-M1", "tbl-deu-mf-M2", "tbl-deu-mf-M3", "tbl-deu-mf-MC"].includes(targetId)) {
        setDEUUnit(u);
      }
      openTablePopout(targetId, targetTitle);
    }
  }

  function syncPopoutScopeDropdowns() {
    const selMf = document.getElementById("sel-pop-mf") as HTMLSelectElement | null;
    const selLn = document.getElementById("sel-pop-line") as HTMLSelectElement | null;
    if (selMf && selMf.options.length <= 1 && DATA?.meta?.minifactories) {
      (DATA.meta.minifactories || []).forEach((mf: string) => {
        const opt = document.createElement("option");
        opt.value = mf;
        opt.textContent = mf;
        selMf.appendChild(opt);
      });
    }
    if (selLn && selLn.options.length <= 1 && DATA) {
      const lineSet = new Set<string>();
      (DATA.products || []).forEach((p: any) => { if (p.line) lineSet.add(p.line); });
      (DATA.daily_exec?.lines || []).forEach((ln: string) => { if (ln) lineSet.add(ln); });
      Array.from(lineSet).sort().forEach(ln => {
        const opt = document.createElement("option");
        opt.value = ln;
        opt.textContent = ln;
        selLn.appendChild(opt);
      });
    }
    if (selMf) selMf.value = STATE.mf;
    if (selLn) selLn.value = STATE.line;
  }

  function onPopoutScopeFilterChange() {
    const selMf = document.getElementById("sel-pop-mf") as HTMLSelectElement | null;
    const selLn = document.getElementById("sel-pop-line") as HTMLSelectElement | null;
    if (selMf) {
      STATE.mf = selMf.value;
      const topMf = document.getElementById("sel-mf") as HTMLSelectElement | null;
      if (topMf) topMf.value = STATE.mf;
    }
    if (selLn) {
      STATE.line = selLn.value;
      const topLn = document.getElementById("sel-line") as HTMLSelectElement | null;
      if (topLn) topLn.value = STATE.line;
    }
    renderAll();
    const ctx = STATE.popoutCtx;
    if (!ctx) return;
    if (ctx.type === "DATE_MAT") openDateMaterialPopout(ctx.dateStr);
    else if (ctx.type === "MF") openMFProductPopout(ctx.mfCode, ctx.titleLabel);
    else if (ctx.type === "TABLE") openTablePopout(ctx.tableId, ctx.title);
  }

  function openTablePopout(tableId: string, title: string) {
    const srcTable = document.getElementById(tableId);
    if (!srcTable) return;
    if (tableId === "tbl-exec-qty") STATE.popoutUnit = "QTY";
    else if (tableId === "tbl-exec-val") STATE.popoutUnit = "VAL";
    else STATE.popoutUnit = STATE.deuUnit;
    syncPopoutUnitButtons();
    syncPopoutScopeDropdowns();

    STATE.popoutCtx = { type: "TABLE", tableId, title };
    const titleEl = document.getElementById("popout-win-title");
    if (titleEl) titleEl.textContent = `${title} — As of ${CAL_MAP[STATE.selectedDate]?.display || STATE.selectedDate}`;
    const searchEl = document.getElementById("inp-popout-search") as HTMLInputElement | null;
    if (searchEl) searchEl.value = "";

    const clone = srcTable.cloneNode(true) as HTMLElement;
    clone.id = "tbl-popout-active";
    const body = document.getElementById("popout-win-body");
    if (body) {
      body.innerHTML = "";
      body.appendChild(clone);
    }

    const csvBtn = document.getElementById("btn-popout-csv");
    if (csvBtn) csvBtn.onclick = () => exportTableCSV("tbl-popout-active", title.replace(/\s+/g, "_") + ".csv");
    document.getElementById("modal-popout")?.classList.add("open");
  }

  function closeTablePopout() {
    document.getElementById("modal-popout")?.classList.remove("open");
    STATE.popoutCtx = null;
  }

  function openDateMaterialPopout(dateStr?: string) {
    const targetDate = dateStr || STATE.selectedDate;
    if (!targetDate) return;

    if (!STATE.popoutCtx || STATE.popoutCtx.type !== "DATE_MAT") {
      STATE.popoutUnit = STATE.deuUnit;
    }
    STATE.popoutCtx = { type: "DATE_MAT", dateStr: targetDate };
    syncPopoutUnitButtons();
    syncPopoutScopeDropdowns();

    const isVal = STATE.popoutUnit === "VAL";
    const dispDate = CAL_MAP[targetDate]?.display || targetDate;
    const scopeTags: string[] = [];
    if (STATE.mf !== "ALL") scopeTags.push(`MF: ${STATE.mf}`);
    if (STATE.line !== "ALL") scopeTags.push(`Line: ${STATE.line}`);
    const scopeStr = scopeTags.length ? ` | ${scopeTags.join(" • ")}` : " | All MF & Lines";

    const titleEl = document.getElementById("popout-win-title");
    if (titleEl) {
      titleEl.textContent =
        `Date Drill-Down wrt Material: ${dispDate} (${isVal ? "Value: " + scaleUnitLabel() : "Quantity: Nos"})${scopeStr}`;
    }
    const searchEl = document.getElementById("inp-popout-search") as HTMLInputElement | null;
    if (searchEl) searchEl.value = "";

    const partDaily = (DATA.daily_exec?.part_daily || []).filter((r: any) =>
      r.date === targetDate && matchesMFAndLine(r.mf, r.line)
    );

    partDaily.sort((a: any, b: any) => {
      const va = isVal ? Math.max(b.plan_v, b.act_v) : Math.max(b.plan_q, b.act_q);
      const vb = isVal ? Math.max(a.plan_v, a.act_v) : Math.max(a.plan_q, a.act_q);
      return va - vb;
    });

    let totP = 0, totA = 0, totValA = 0;
    let rowsHtml = "";
    partDaily.forEach((r: any, idx: number) => {
      const isMach = r.mf === "M/C";
      const useV = isVal && !isMach;
      const pVal = useV ? r.plan_v : r.plan_q;
      const aVal = useV ? r.act_v : r.act_q;
      const diff = aVal - pVal;
      const pva = pVal > 0 ? (aVal / pVal * 100) : (aVal > 0 ? 100 : 0);
      const fmtM = (v: number) => useV ? fmtVal(v) : fmtQty(v);

      if (!isVal || !isMach) {
        totP += pVal;
        totA += aVal;
      }
      totValA += r.act_v;

      rowsHtml += `
        <tr>
          <td class="center">${idx + 1}</td>
          <td style="font-weight:800">${escHtml(r.mf)}</td>
          <td>${escHtml(r.line)}</td>
          <td style="font-weight:800;color:var(--blue)">${escHtml(r.part)}</td>
          <td>${escHtml(r.name)}</td>
          <td class="num">${isMach ? "--" : ("₹" + Number(r.price || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }))}</td>
          <td class="num" style="color:var(--blue);font-weight:700">${fmtM(pVal)}${isVal && isMach ? " Nos" : ""}</td>
          <td class="num" style="color:var(--green);font-weight:800">${fmtM(aVal)}${isVal && isMach ? " Nos" : ""}</td>
          <td class="num" style="color:${diff >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${diff >= 0 ? '+' : ''}${fmtM(diff)}</td>
          <td class="num"><span class="pill ${pva >= 95 ? 'green' : (pva >= 80 ? 'amber' : 'red')}">${pva.toFixed(1)}%</span></td>
          <td class="num" style="font-weight:700">${isMach ? "--" : fmtVal(r.act_v)}</td>
        </tr>
      `;
    });

    const totDiff = totA - totP;
    const totPva = totP > 0 ? (totA / totP * 100) : (totA > 0 ? 100 : 0);
    const fmtTot = (v: number) => isVal ? fmtVal(v) : fmtQty(v);

    const tblHtml = `
      <table class="data-grid" id="tbl-popout-active">
        <thead>
          <tr>
            <th class="center" style="width:45px;">#</th>
            <th>MF</th>
            <th>Line</th>
            <th>Material / Part No.</th>
            <th>Material Description</th>
            <th class="num">Unit Price</th>
            <th class="num">${dispDate} Plan</th>
            <th class="num">${dispDate} Actual</th>
            <th class="num">Variance</th>
            <th class="num">PVA %</th>
            <th class="num">Actual Value</th>
          </tr>
        </thead>
        <tbody>
          ${rowsHtml || `<tr><td colspan="11" class="center" style="padding:18px;color:var(--text-muted)">No material records found for ${escHtml(dispDate)} under current filter.</td></tr>`}
        </tbody>
        <tfoot>
          <tr>
            <td colspan="6">TOTAL (${partDaily.length} Materials on ${escHtml(dispDate)})</td>
            <td class="num">${fmtTot(totP)}</td>
            <td class="num">${fmtTot(totA)}</td>
            <td class="num" style="color:${totDiff >= 0 ? 'var(--green)' : 'var(--red)'}">${totDiff >= 0 ? '+' : ''}${fmtTot(totDiff)}</td>
            <td class="num">${totPva.toFixed(1)}%</td>
            <td class="num">${fmtVal(totValA)}</td>
          </tr>
        </tfoot>
      </table>
    `;

    const body = document.getElementById("popout-win-body");
    if (body) body.innerHTML = tblHtml;
    const csvBtn = document.getElementById("btn-popout-csv");
    if (csvBtn) csvBtn.onclick = () => exportTableCSV("tbl-popout-active", `Date_${targetDate}_Material_Breakdown.csv`);
    document.getElementById("modal-popout")?.classList.add("open");
  }

  function openMFProductPopout(mfShortCode: string, titleLabel: string) {
    if (!STATE.popoutCtx || STATE.popoutCtx.type !== "MF") {
      STATE.popoutUnit = STATE.deuUnit;
    }
    STATE.popoutCtx = { type: "MF", mfCode: mfShortCode, titleLabel };
    syncPopoutUnitButtons();
    syncPopoutScopeDropdowns();

    const snap = computeMetricsForSelectedDate();
    const isMach = mfShortCode === "M/C";
    const isVal = STATE.popoutUnit === "VAL" && !isMach;

    const mfParts = (snap.parts || [])
      .filter((p: any) => normalizeMFShortJS(p.mf) === mfShortCode && (STATE.line === "ALL" || String(p.line || "").toLowerCase() === STATE.line.toLowerCase()))
      .sort((a: any, b: any) => (isVal ? (b.cumm_plan_v - a.cumm_plan_v) : (b.cumm_plan_q - a.cumm_plan_q)));

    const titleEl = document.getElementById("popout-win-title");
    if (titleEl) {
      titleEl.textContent =
        `${titleLabel} — Product-Level Plan vs Actual (${isVal ? "Value: " + scaleUnitLabel() : "Quantity: Nos"}) | As of ${snap.displayDate}`;
    }
    const searchEl = document.getElementById("inp-popout-search") as HTMLInputElement | null;
    if (searchEl) searchEl.value = "";

    let tMonthQ = 0, tDayP = 0, tDayA = 0, tCumP = 0, tCumA = 0, tCumValA = 0;
    let rowsHtml = "";

    mfParts.forEach((p: any, idx: number) => {
      const dp = isVal ? p.day_plan_v : p.day_plan_q;
      const da = isVal ? p.day_act_v : p.day_act_q;
      const cp = isVal ? p.cumm_plan_v : p.cumm_plan_q;
      const ca = isVal ? p.cumm_act_v : p.cumm_act_q;
      const diff = ca - cp;
      const pva = cp > 0 ? (ca / cp * 100) : (ca > 0 ? 100 : 0);
      const fmtM = (v: number) => isVal ? fmtVal(v) : fmtQty(v);

      tMonthQ += p.tot_month_plan_q;
      tDayP += dp;
      tDayA += da;
      tCumP += cp;
      tCumA += ca;
      tCumValA += p.cumm_act_v;

      rowsHtml += `
        <tr>
          <td class="center">${idx + 1}</td>
          <td>${escHtml(p.line || "--")}</td>
          <td style="font-weight:800;color:var(--blue)">${escHtml(p.part)}</td>
          <td>${escHtml(p.name)}</td>
          <td class="num">${isMach ? "--" : ("₹" + Number(p.unit_price || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }))}</td>
          <td class="num">${fmtQty(p.tot_month_plan_q)}</td>
          <td class="num" style="color:var(--blue);font-weight:700">${fmtM(dp)}</td>
          <td class="num" style="color:var(--green);font-weight:800">${fmtM(da)}</td>
          <td class="num">${fmtM(cp)}</td>
          <td class="num" style="font-weight:800">${fmtM(ca)}</td>
          <td class="num" style="color:${diff >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${diff >= 0 ? '+' : ''}${fmtM(diff)}</td>
          <td class="num"><span class="pill ${pva >= 95 ? 'green' : (pva >= 80 ? 'amber' : 'red')}">${pva.toFixed(1)}%</span></td>
          <td class="num" style="font-weight:700">${isMach ? "--" : fmtVal(p.cumm_act_v)}</td>
        </tr>
      `;
    });

    const totDiff = tCumA - tCumP;
    const totPva = tCumP > 0 ? (tCumA / tCumP * 100) : (tCumA > 0 ? 100 : 0);
    const fmtM = (v: number) => isVal ? fmtVal(v) : fmtQty(v);

    const tblHtml = `
      <table class="data-grid" id="tbl-popout-active">
        <thead>
          <tr>
            <th class="center" style="width:45px;">#</th>
            <th>Line</th>
            <th>Product Number</th>
            <th>Product Name</th>
            <th class="num">Unit Price</th>
            <th class="num">Month Plan (Nos)</th>
            <th class="num">Date Plan</th>
            <th class="num">Date Actual</th>
            <th class="num">Cumm Plan</th>
            <th class="num">Cumm Actual</th>
            <th class="num">Variance</th>
            <th class="num">PVA %</th>
            <th class="num">Cumm Act Val</th>
          </tr>
        </thead>
        <tbody>
          ${rowsHtml || `<tr><td colspan="13" class="center" style="padding:18px;color:var(--text-muted)">No products mapped to ${escHtml(titleLabel)}.</td></tr>`}
        </tbody>
        <tfoot>
          <tr>
            <td colspan="5">TOTAL ${escHtml(titleLabel)} (${mfParts.length} Products)</td>
            <td class="num">${fmtQty(tMonthQ)}</td>
            <td class="num">${fmtM(tDayP)}</td>
            <td class="num">${fmtM(tDayA)}</td>
            <td class="num">${fmtM(tCumP)}</td>
            <td class="num">${fmtM(tCumA)}</td>
            <td class="num" style="color:${totDiff >= 0 ? 'var(--green)' : 'var(--red)'}">${totDiff >= 0 ? '+' : ''}${fmtM(totDiff)}</td>
            <td class="num">${totPva.toFixed(1)}%</td>
            <td class="num">${isMach ? "--" : fmtVal(tCumValA)}</td>
          </tr>
        </tfoot>
      </table>
    `;

    const body = document.getElementById("popout-win-body");
    if (body) body.innerHTML = tblHtml;
    const csvBtn = document.getElementById("btn-popout-csv");
    if (csvBtn) csvBtn.onclick = () => exportTableCSV("tbl-popout-active", `${mfShortCode.replace("/", "")}_Product_Breakdown.csv`);
    document.getElementById("modal-popout")?.classList.add("open");
  }

  function filterPopoutTable() {
    const q = ((document.getElementById("inp-popout-search") as HTMLInputElement | null)?.value || "").trim().toLowerCase();
    const tbl = document.getElementById("tbl-popout-active");
    if (!tbl) return;
    tbl.querySelectorAll("tbody tr").forEach((tr: any) => {
      const txt = (tr.innerText || "").toLowerCase();
      tr.style.display = (!q || txt.includes(q)) ? "" : "none";
    });
  }

  function drillDownAction() {
    if (STATE.activeTab === "rmpm") {
      if (STATE.rmpmSubtab !== "crit") {
        switchRMPMSubtab("crit", document.getElementById("btn-sub-crit"));
      }
      rmpmDrillDown();
      return;
    }
    if (STATE.activeTab === "exec2" || STATE.activeTab === "daily-exec") {
      const mfs = DATA.meta.minifactories || [];
      if (STATE.mf === "ALL" && mfs.length === 1) {
        STATE.mf = mfs[0];
        const selMf = document.getElementById("sel-mf") as HTMLSelectElement | null;
        if (selMf) selMf.value = mfs[0];
      }
      const partsBtn = document.querySelectorAll(".tab-btn")[2] as HTMLElement;
      switchTab("parts", partsBtn);
      renderAll();
    }
  }

  function drillUpAction() {
    if (STATE.activeTab === "rmpm") {
      rmpmDrillUp();
      return;
    }
    if (STATE.mf !== "ALL") {
      STATE.mf = "ALL";
      STATE.line = "ALL";
      const selMf = document.getElementById("sel-mf") as HTMLSelectElement | null;
      if (selMf) selMf.value = "ALL";
      const selLn = document.getElementById("sel-line") as HTMLSelectElement | null;
      if (selLn) selLn.value = "ALL";
    }
    const execBtn = document.querySelectorAll(".tab-btn")[1] as HTMLElement;
    switchTab("exec2", execBtn);
    renderAll();
  }

  function drillToMiniFactory(mf: string) {
    const selMf = document.getElementById("sel-mf") as HTMLSelectElement | null;
    if (selMf) selMf.value = mf;
    STATE.mf = mf;
    const partsBtn = document.querySelectorAll(".tab-btn")[2] as HTMLElement;
    switchTab("parts", partsBtn);
    renderAll();
  }

  function switchRMPMSubtab(subId: string, btn: HTMLElement | null) {
    STATE.rmpmSubtab = subId;
    document.querySelectorAll(".subpane").forEach(p => p.classList.remove("active"));
    document.querySelectorAll(".subtab-btn").forEach(b => b.classList.remove("active"));
    document.getElementById("subpane-rmpm-" + subId)?.classList.add("active");
    if (btn) btn.classList.add("active");
  }

  function setRMPMWeek(wId: string) {
    STATE.rmpmWeek = wId;
    renderRMPMSchedule();
  }

  function rmpmDrillDown() {
    const weeks = (DATA.rmpm && DATA.rmpm.weeks) || [];
    if (!weeks.length) return;
    if (STATE.rmpmWeek === "ALL") {
      const cut = DATA.rmpm.cutoff_date || STATE.selectedDate;
      const found = weeks.find((w: any) => (w.dates || []).includes(cut));
      STATE.rmpmWeek = found ? found.id : weeks[0].id;
    } else {
      const idx = weeks.findIndex((w: any) => w.id === STATE.rmpmWeek);
      if (idx >= 0 && idx + 1 < weeks.length) {
        STATE.rmpmWeek = weeks[idx + 1].id;
      }
    }
    renderRMPMSchedule();
  }

  function rmpmDrillUp() {
    STATE.rmpmWeek = "ALL";
    renderRMPMSchedule();
  }

  function togglePanel(panelId: string) {
    const pnl = document.getElementById(panelId);
    if (!pnl) return;
    pnl.classList.toggle("collapsed");
    setTimeout(() => drawProductionComboChart(), 50);
  }

  function collapseExpandAllPanels(collapse: boolean) {
    document.querySelectorAll(".panel").forEach(p => p.classList.toggle("collapsed", collapse));
    if (!collapse) setTimeout(() => drawProductionComboChart(), 50);
  }

  function setSort(tableKey: string, col: string) {
    const s = STATE.sort[tableKey];
    if (s.col === col) {
      s.dir = s.dir === "asc" ? "desc" : "asc";
    } else {
      s.col = col;
      s.dir = "asc";
    }
    renderAll();
  }

  function sortArray(arr: any[], tableKey: string) {
    const { col, dir } = STATE.sort[tableKey];
    const mult = dir === "asc" ? 1 : -1;
    return [...arr].sort((a, b) => {
      const va = a[col];
      const vb = b[col];
      if (typeof va === "number" && typeof vb === "number") return (va - vb) * mult;
      return String(va || "").localeCompare(String(vb || "")) * mult;
    });
  }

  function sortIcon(tableKey: string, col: string) {
    const s = STATE.sort[tableKey];
    if (s.col !== col) return `<span class="sort-ind">⇅</span>`;
    return `<span class="sort-ind" style="color:var(--blue)">${s.dir === "asc" ? "▲" : "▼"}</span>`;
  }
  function populateDropdowns() {
    if (!DATA || !DATA.meta) return;
    const m = DATA.meta;

    Object.keys(CAL_MAP).forEach(k => delete CAL_MAP[k]);
    (m.calendar || []).forEach((c: any) => {
      CAL_MAP[c.date] = c;
    });

    const selMf = document.getElementById("sel-mf") as HTMLSelectElement | null;
    if (selMf) {
      selMf.innerHTML = `<option value="ALL">All MF</option>`;
      (m.minifactories || []).forEach((mf: string) => {
        const opt = document.createElement("option");
        opt.value = mf;
        opt.textContent = mf;
        selMf.appendChild(opt);
      });
      selMf.value = STATE.mf;
    }

    const selLine = document.getElementById("sel-line") as HTMLSelectElement | null;
    if (selLine) {
      selLine.innerHTML = `<option value="ALL">All Lines</option>`;
      const lineSet = new Set<string>();
      (DATA.products || []).forEach((p: any) => { if (p.line) lineSet.add(p.line); });
      (DATA.daily_exec?.lines || []).forEach((ln: string) => { if (ln) lineSet.add(ln); });
      (DATA.crm?.lines || []).forEach((ln: string) => { if (ln) lineSet.add(ln); });
      Array.from(lineSet).sort().forEach(ln => {
        const opt = document.createElement("option");
        opt.value = ln;
        opt.textContent = ln;
        selLine.appendChild(opt);
      });
      selLine.value = STATE.line;
    }

    const selDate = document.getElementById("sel-top-date") as HTMLSelectElement | null;
    if (selDate) {
      selDate.innerHTML = "";
      const calList = m.calendar || [];
      calList.forEach((c: any) => {
        const opt = document.createElement("option");
        opt.value = c.date;
        opt.textContent = `${c.display} (${c.is_working ? "Working" : "Holiday/Off"})`;
        selDate.appendChild(opt);
      });
      if (!STATE.selectedDate || !CAL_MAP[STATE.selectedDate]) {
        STATE.selectedDate = m.default_ref_date || (calList.length ? calList[calList.length - 1].date : "");
      }
      if (STATE.selectedDate) {
        selDate.value = STATE.selectedDate;
      }
    }

    const selRmpSupp = document.getElementById("sel-rmpm-supp") as HTMLSelectElement | null;
    if (selRmpSupp && DATA.rmpm && DATA.rmpm.suppliers) {
      selRmpSupp.innerHTML = `<option value="ALL">All Suppliers</option>`;
      DATA.rmpm.suppliers.forEach((s: string) => {
        const opt = document.createElement("option");
        opt.value = s;
        opt.textContent = s;
        selRmpSupp.appendChild(opt);
      });
    }

    const selCrmLine = document.getElementById("sel-crm-line") as HTMLSelectElement | null;
    if (selCrmLine && DATA.crm && DATA.crm.lines) {
      selCrmLine.innerHTML = `<option value="ALL">All Lines</option>`;
      DATA.crm.lines.forEach((ln: string) => {
        const opt = document.createElement("option");
        opt.value = ln;
        opt.textContent = ln;
        selCrmLine.appendChild(opt);
      });
    }

    if (DATA.manpower && DATA.manpower.available) {
      const selMpYr = document.getElementById("sel-mp-year") as HTMLSelectElement | null;
      if (selMpYr) {
        selMpYr.innerHTML = "";
        (DATA.manpower.years || []).forEach((y: string) => {
          const opt = document.createElement("option");
          opt.value = y;
          opt.textContent = y;
          selMpYr.appendChild(opt);
        });
        if (!STATE.mpYear) STATE.mpYear = DATA.manpower.default_year || "";
        if (STATE.mpYear) selMpYr.value = STATE.mpYear;
      }
      if (!STATE.mpMonth) STATE.mpMonth = DATA.manpower.default_month || "";
      populateMPMonthDropdown(STATE.mpMonth);

      const selMpShift = document.getElementById("sel-mp-shift") as HTMLSelectElement | null;
      if (selMpShift) {
        selMpShift.innerHTML = `<option value="ALL">All Shifts</option>`;
        (DATA.manpower.shifts || []).forEach((s: string) => {
          const opt = document.createElement("option");
          opt.value = s;
          opt.textContent = s;
          selMpShift.appendChild(opt);
        });
      }

      const selMpCat = document.getElementById("sel-mp-cat") as HTMLSelectElement | null;
      if (selMpCat) {
        selMpCat.innerHTML = `<option value="ALL">All Categories</option>`;
        (DATA.manpower.categories || []).forEach((c: string) => {
          const opt = document.createElement("option");
          opt.value = c;
          opt.textContent = c;
          selMpCat.appendChild(opt);
        });
      }
    }
  }

  function onTopDateChange(newDate: string) {
    STATE.selectedDate = newDate;
    renderAll();
  }

  function switchTab(tabId: string, btn: HTMLElement | null) {
    STATE.activeTab = tabId;
    document.querySelectorAll(".view-pane").forEach(p => p.classList.remove("active"));
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.getElementById("view-" + tabId)?.classList.add("active");
    if (btn) btn.classList.add("active");
    const subBar = document.getElementById("rmpm-inline-subtabs");
    if (subBar) subBar.classList.toggle("visible", tabId === "rmpm");
    setTimeout(() => {
      drawProductionComboChart();
      draw4MSplitChart();
      renderDailyExecutiveUpdate();
      renderManpowerTab();
    }, 30);
  }

  function onFilterChange() {
    STATE.mf = (document.getElementById("sel-mf") as HTMLSelectElement | null)?.value || "ALL";
    STATE.line = (document.getElementById("sel-line") as HTMLSelectElement | null)?.value || "ALL";
    STATE.targetSrc = (document.getElementById("sel-target-src") as HTMLSelectElement | null)?.value || "AUTO";
    STATE.planMode = (document.getElementById("sel-plan-mode") as HTMLSelectElement | null)?.value || "BOTH";
    STATE.scale = (document.getElementById("sel-scale") as HTMLSelectElement | null)?.value || "M";
    renderAll();
  }

  function setGraphUnit(u: string) {
    STATE.graphUnit = u;
    document.getElementById("btn-g-val")?.classList.toggle("active", u === "VAL");
    document.getElementById("btn-g-qty")?.classList.toggle("active", u === "QTY");
    drawProductionComboChart();
  }

  function setGraphSeries(mode: string) {
    STATE.graphSeries = mode;
    document.getElementById("btn-ser-both")?.classList.toggle("active", mode === "BOTH");
    document.getElementById("btn-ser-cumm")?.classList.toggle("active", mode === "CUMM");
    document.getElementById("btn-ser-daily")?.classList.toggle("active", mode === "DAILY");
    drawProductionComboChart();
  }

  function setPartStatusFilter(flt: string, btn: HTMLElement | null) {
    STATE.partFilter = flt;
    document.querySelectorAll("#view-parts .panel-tools .btn-xs").forEach((b: any) => {
      if (b.id && b.id.startsWith("flt-")) b.classList.remove("active");
    });
    if (btn) btn.classList.add("active");
    renderAll();
  }

  function toggleRedHighlighter() {
    STATE.redHighlighter = !STATE.redHighlighter;
    document.getElementById("btn-hl")?.classList.toggle("active-hl", STATE.redHighlighter);
  }

  function toggleTheme() {
    document.body.classList.toggle("light-mode");
    const isLight = document.body.classList.contains("light-mode");
    const btn = document.getElementById("btn-theme");
    if (btn) btn.textContent = isLight ? "🌙" : "☀️";
    drawProductionComboChart();
    renderDailyExecutiveUpdate();
  }

  function resetFilters() {
    const selMf = document.getElementById("sel-mf") as HTMLSelectElement | null;
    if (selMf) selMf.value = "ALL";
    const selLn = document.getElementById("sel-line") as HTMLSelectElement | null;
    if (selLn) selLn.value = "ALL";
    const selPm = document.getElementById("sel-plan-mode") as HTMLSelectElement | null;
    if (selPm) selPm.value = "BOTH";
    const selSc = document.getElementById("sel-scale") as HTMLSelectElement | null;
    if (selSc) selSc.value = "M";
    const inpQ = document.getElementById("inp-qty-search") as HTMLInputElement | null;
    if (inpQ) inpQ.value = "";
    const inpP = document.getElementById("inp-part-search") as HTMLInputElement | null;
    if (inpP) inpP.value = "";
    STATE.mf = "ALL";
    STATE.line = "ALL";
    STATE.planMode = "BOTH";
    STATE.scale = "M";
    STATE.partFilter = "ALL";
    STATE.graphSeries = "BOTH";
    STATE.rmpmWeek = "ALL";
    setGraphSeries("BOTH");
    if (DATA?.meta?.default_ref_date) {
      STATE.selectedDate = DATA.meta.default_ref_date;
      const selDt = document.getElementById("sel-top-date") as HTMLSelectElement | null;
      if (selDt) selDt.value = STATE.selectedDate;
    }
    renderAll();
  }

  function renderAll() {
    if (!DATA) return;
    const snap = computeMetricsForSelectedDate();
    const hdrSub = document.getElementById("hdr-sub-meta");
    if (hdrSub) {
      hdrSub.textContent =
        `Selected Date: ${snap.displayDate} | Working Days Elapsed: ${snap.elapsedWorkDays}/${snap.totWorkDays} (${snap.prorataPct}% Prorata) | Remaining: ${snap.remainingWorkDays}d`;
    }

    const filteredParts = snap.parts.filter((r: any) => matchesMFAndLine(r.mf, r.line));

    renderKPIs(snap, filteredParts);
    drawProductionComboChart(snap, filteredParts);
    renderExecIIHalves(snap, filteredParts);
    renderPartsTable(snap, filteredParts);
    render4MTab(snap);
    renderRMPMSchedule();
    renderRMPMOtherSubtab();
    renderCRMTab();
    renderDailyExecutiveUpdate();
    renderManpowerTab();
  }

  function toggleCalloutDrawer() {
    const dr = document.getElementById("callout-drawer");
    if (!dr) return;
    dr.classList.toggle("open");
    renderCalloutList();
  }

  async function addDashboardCallout() {
    const sec = (document.getElementById("co-section") as HTMLSelectElement | null)?.value || "General";
    const txtEl = document.getElementById("co-text") as HTMLTextAreaElement | null;
    const txt = (txtEl?.value || "").trim();
    if (!txt) return;
    const newItem = {
      id: "CO_" + Date.now(),
      section: sec,
      mf: STATE.mf,
      line: STATE.line,
      date: STATE.selectedDate || "",
      text: txt,
    };
    CALLOUT_NOTES.unshift(newItem);
    if (txtEl) txtEl.value = "";
    try { localStorage.setItem("EXEC2_CALLOUT_NOTES", JSON.stringify(CALLOUT_NOTES)); } catch { /* ignore */ }
    renderCalloutList();
    try {
      await fetch("/api/save_callout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(newItem),
      });
    } catch { /* ignore */ }
  }

  async function removeDashboardCallout(id: string) {
    CALLOUT_NOTES = CALLOUT_NOTES.filter(x => x.id !== id);
    try { localStorage.setItem("EXEC2_CALLOUT_NOTES", JSON.stringify(CALLOUT_NOTES)); } catch { /* ignore */ }
    renderCalloutList();
    try {
      await fetch("/api/delete_callout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
    } catch { /* ignore */ }
  }

  const CALLOUT_LABELS: Record<string, string> = {
    "chart-deu-plant": "1A. Plant Cumulative Graph",
    "chart-deu-plant-daily": "1B. Plant Daily Graph",
    "chart-deu-week": "2. Week-Wise Rollover Gantt",
    "chart-deu-mf-M1": "3A. MF1 (M1) Graph",
    "chart-deu-mf-M2": "3B. MF2 (M2) Graph",
    "chart-deu-mf-M3": "3C. MF3 (M3) Graph",
    "chart-deu-mf-MC": "3D. Machining (M/C) Graph",
  };

  function renderCalloutList() {
    const cntEl = document.getElementById("callout-badge-cnt");
    const listEl = document.getElementById("callout-items-list");
    if (cntEl) cntEl.textContent = String(CALLOUT_NOTES.length);

    Object.keys(CALLOUT_LABELS).forEach(cid => {
      const hookEl = document.getElementById("hook-co-" + cid);
      if (!hookEl) return;
      const notesForCard = CALLOUT_NOTES.filter(n => n.section === cid);
      if (!notesForCard.length) {
        hookEl.innerHTML = "";
        return;
      }
      hookEl.innerHTML = notesForCard.map(n => `
        <div style="margin:3px 8px 4px 8px;padding:4px 8px;background:rgba(37,99,235,0.10);border-left:3px solid var(--orange);border-radius:4px;font-size:10px;display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <span><strong>📌 Callout:</strong> ${escHtml(n.text)}</span>
          <button class="btn-xs" style="padding:0 4px;font-size:9px;" onclick="removeDashboardCallout('${escHtml(n.id)}')">✕</button>
        </div>
      `).join("");
    });

    if (!listEl) return;
    if (!CALLOUT_NOTES.length) {
      listEl.innerHTML = `<div style="color:var(--text-muted);font-size:10px;text-align:center;padding:8px;">No callout notes added yet.</div>`;
      return;
    }
    listEl.innerHTML = CALLOUT_NOTES.map(n => `
      <div class="callout-pin-chip">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:2px;">
          <span style="font-weight:800;color:var(--blue);">${escHtml(CALLOUT_LABELS[n.section] || n.section)} ${n.mf !== "ALL" ? "• " + escHtml(n.mf) : ""} ${n.line !== "ALL" ? "• " + escHtml(n.line) : ""}</span>
          <button class="btn-xs" style="padding:1px 5px;font-size:9px;" onclick="removeDashboardCallout('${escHtml(n.id)}')">✕</button>
        </div>
        <div style="white-space:pre-wrap;word-break:break-word;">${escHtml(n.text)}</div>
      </div>
    `).join("");
  }

  function downloadActiveSnapshot() {
    if (STATE.activeTab === "daily-exec") {
      downloadDailyExecSnapshotImage();
    } else {
      downloadMDSnapshotImage();
    }
  }

  function setDEUUnit(u: string) {
    STATE.deuUnit = u;
    document.getElementById("btn-deu-val")?.classList.toggle("active", u === "VAL");
    document.getElementById("btn-deu-qty")?.classList.toggle("active", u === "QTY");
    renderDailyExecutiveUpdate();
  }

  function setDEUViewMode(mode: string) {
    STATE.deuViewMode = mode;
    document.getElementById("btn-deu-both")?.classList.toggle("active", mode === "BOTH");
    document.getElementById("btn-deu-graph")?.classList.toggle("active", mode === "GRAPH");
    document.getElementById("btn-deu-table")?.classList.toggle("active", mode === "TABLE");

    const showG = mode === "BOTH" || mode === "GRAPH";
    const showT = mode === "BOTH" || mode === "TABLE";
    document.querySelectorAll("#view-daily-exec .deu-g-sec").forEach((el: any) => {
      el.style.display = showG ? "block" : "none";
      if (el.classList.contains("deu-mf-chart-area")) {
        el.style.height = mode === "GRAPH" ? "265px" : "195px";
      } else {
        el.style.height = mode === "GRAPH" ? "310px" : "225px";
      }
    });
    document.querySelectorAll("#view-daily-exec .deu-t-sec").forEach((el: any) => {
      el.style.display = showT ? "block" : "none";
      el.style.maxHeight = mode === "TABLE" ? "340px" : "195px";
    });
    if (showG) {
      setTimeout(() => renderDailyExecutiveUpdate(), 30);
    }
  }

  function drawPlantCummDeltaSVG(boxId: string, rows: any[], fmtFn: (v: number) => string) {
    const box = document.getElementById(boxId);
    if (!box || box.clientWidth < 60) return;
    if (!rows.length) {
      box.innerHTML = `<div style="padding:18px;color:var(--text-muted)">No cumulative data for selected MF / Line filter.</div>`;
      return;
    }

    let rPlan = 0, rAct = 0;
    const series = rows.map(r => {
      rPlan += r.plan;
      rAct += r.act;
      return { short: r.short, date: r.date, cPlan: rPlan, cAct: rAct, delta: rAct - rPlan };
    });

    const w = box.clientWidth - 8;
    const h = box.clientHeight - 8;
    const fLegend = 10;
    const fAxis = 9.5;
    const fCat = 9.5;

    const padL = 62, padR = 16, padT = 26, padB = 26;
    const plotW = Math.max(80, w - padL - padR);
    const plotH = Math.max(45, h - padT - padB);

    const maxVal = Math.max(1, ...series.map(x => Math.max(x.cPlan, x.cAct))) * 1.18;
    const minVal = Math.min(0, ...series.map(x => x.delta)) * 1.18;
    const nice = computeNiceAxis(maxVal - minVal, 4);
    const yTop = minVal < 0 ? nice.axisMax + minVal : nice.axisMax;
    const yBot = minVal < 0 ? minVal : 0;
    const span = Math.max(1, yTop - yBot);
    const toY = (v: number) => padT + plotH - ((v - yBot) / span) * plotH;
    const stepX = plotW / series.length;

    let svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" shape-rendering="geometricPrecision" text-rendering="geometricPrecision">`;
    svg += `
      <line x1="${padL}" y1="9" x2="${padL + 16}" y2="9" stroke="#17365d" stroke-width="2.5"/>
      <text x="${padL + 20}" y="13" fill="var(--text-main)" font-size="${fLegend}" font-weight="700">Cumm. Plan</text>
      <line x1="${padL + 96}" y1="9" x2="${padL + 112}" y2="9" stroke="#0284c7" stroke-width="2.5"/>
      <text x="${padL + 116}" y="13" fill="var(--text-main)" font-size="${fLegend}" font-weight="700">Cumm. Actual</text>
      <line x1="${padL + 204}" y1="9" x2="${padL + 220}" y2="9" stroke="#ea580c" stroke-width="2.2" stroke-dasharray="4,2"/>
      <text x="${padL + 224}" y="13" fill="var(--text-main)" font-size="${fLegend}" font-weight="800">Delta (Act - Plan)</text>
    `;

    for (let i = 0; i <= 4; i++) {
      const tv = yBot + (span * i / 4);
      const yy = toY(tv);
      svg += `<line x1="${padL}" y1="${yy}" x2="${w - padR}" y2="${yy}" stroke="var(--border)" stroke-dasharray="2,2"/>`;
      svg += `<text x="${padL - 6}" y="${yy + 3}" text-anchor="end" fill="var(--text-main)" font-size="${fAxis}" font-weight="700">${fmtAxisTick(tv)}</text>`;
    }

    const ptsP = series.map((s, i) => `${padL + i * stepX + stepX / 2},${toY(s.cPlan)}`).join(" ");
    const ptsA = series.map((s, i) => `${padL + i * stepX + stepX / 2},${toY(s.cAct)}`).join(" ");
    const ptsD = series.map((s, i) => `${padL + i * stepX + stepX / 2},${toY(s.delta)}`).join(" ");

    svg += `<polyline fill="none" stroke="#17365d" stroke-width="2.5" points="${ptsP}"/>`;
    svg += `<polyline fill="none" stroke="#0284c7" stroke-width="2.5" points="${ptsA}"/>`;
    svg += `<polyline fill="none" stroke="#ea580c" stroke-width="2" stroke-dasharray="4,2" points="${ptsD}"/>`;

    const lblStep = Math.max(1, Math.ceil(series.length / 8));
    series.forEach((s, i) => {
      const cx = padL + i * stepX + stepX / 2;
      const yp = toY(s.cPlan);
      const ya = toY(s.cAct);
      const yd = toY(s.delta);
      const clickAttr = `style="cursor:pointer" onclick="openDateMaterialPopout('${s.date}')"`;
      svg += `<circle cx="${cx}" cy="${yp}" r="3.2" fill="#17365d" ${clickAttr}><title>${s.short} Cumm Plan: ${fmtFn(s.cPlan)}</title></circle>`;
      svg += `<circle cx="${cx}" cy="${ya}" r="3.2" fill="#0284c7" ${clickAttr}><title>${s.short} Cumm Actual: ${fmtFn(s.cAct)}</title></circle>`;
      svg += `<circle cx="${cx}" cy="${yd}" r="3" fill="#ea580c" ${clickAttr}><title>${s.short} Delta: ${s.delta >= 0 ? "+" : ""}${fmtFn(s.delta)}</title></circle>`;

      if (i % lblStep === 0 || i === series.length - 1) {
        const actAbove = ya <= yp;
        const yLblPlan = actAbove ? (yp + 12) : (yp - 6);
        let yLblAct = actAbove ? (ya - 6) : (ya + 12);
        if (Math.abs(yLblPlan - yLblAct) < 11) {
          yLblAct = yLblPlan - 11;
        }
        if (s.cPlan > 0.005) {
          svg += `<text x="${cx}" y="${Math.max(padT + 9, Math.min(padT + plotH - 3, yLblPlan))}" text-anchor="middle" fill="#17365d" font-size="9" font-weight="800">${fmtFn(s.cPlan)}</text>`;
        }
        if (s.cAct > 0.005) {
          svg += `<text x="${cx}" y="${Math.max(padT + 9, Math.min(padT + plotH - 3, yLblAct))}" text-anchor="middle" fill="#0369a1" font-size="9" font-weight="800">${fmtFn(s.cAct)}</text>`;
        }
        const deltaStr = (s.delta >= 0 ? "+" : "") + fmtFn(s.delta);
        let yLblDel = yd - 6;
        if (Math.abs(yLblDel - yLblPlan) < 11 || Math.abs(yLblDel - yLblAct) < 11) {
          yLblDel = yd + 12;
        }
        svg += `<text x="${cx}" y="${Math.max(padT + 9, Math.min(padT + plotH - 3, yLblDel))}" text-anchor="middle" fill="#c2410c" font-size="9" font-weight="900">${deltaStr}</text>`;
      }
      if (i % lblStep === 0 || i === series.length - 1) {
        svg += `<text x="${cx}" y="${padT + plotH + fCat + 3}" text-anchor="middle" ${clickAttr} fill="var(--text-main)" font-size="${fCat}" font-weight="700">${s.short}</text>`;
      }
    });

    svg += `</svg>`;
    box.innerHTML = svg;
  }

  function drawGroupedBarSVG(boxId: string, categories: string[], planArr: number[], actArr: number[], fmtFn: (v: number) => string, compact = false, rawDates: string[] = []) {
    const box = document.getElementById(boxId);
    if (!box || box.clientWidth < 60) return;
    if (!categories.length) {
      box.innerHTML = `<div style="padding:18px;color:var(--text-muted)">No date-wise data for selected MF / Line filter.</div>`;
      return;
    }

    const w = box.clientWidth - 8;
    const h = box.clientHeight - 8;

    const densityScale = Math.max(0.88, Math.min(1.18, Math.sqrt((w * h) / (compact ? 115000 : 155000)) * (9 / Math.max(6, categories.length))));
    const fLegend = Math.round(Math.max(9.5, Math.min(11.5, 10 * densityScale)));
    const fAxis = Math.round(Math.max(9, Math.min(11, 9.5 * densityScale)));
    const fCat = Math.round(Math.max(9, Math.min(11, 9.5 * densityScale)));
    const fValLbl = Math.round(Math.max(8, Math.min(10, 8.5 * densityScale)));

    const padL = compact ? 56 : 64;
    const padR = 14, padT = fLegend + 18, padB = fCat + 30;
    const plotW = Math.max(80, w - padL - padR);
    const plotH = Math.max(45, h - padT - padB);

    const rawMax = Math.max(1, ...planArr, ...actArr) * 1.22;
    const nice = computeNiceAxis(rawMax, 4);
    const maxV = nice.axisMax;

    const grpW = plotW / categories.length;
    const barW = Math.min(22, Math.max(5, (grpW * 0.74) / 2));

    let svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" shape-rendering="geometricPrecision" text-rendering="geometricPrecision">`;
    svg += `
      <rect x="${padL}" y="4" width="${fLegend}" height="${fLegend}" fill="#17365d" rx="2"/>
      <text x="${padL + fLegend + 5}" y="${4 + fLegend - 1}" fill="var(--text-main)" font-size="${fLegend}" font-weight="700">Plan (P)</text>
      <rect x="${padL + fLegend + 76}" y="4" width="${fLegend}" height="${fLegend}" fill="#38bdf8" rx="2"/>
      <text x="${padL + fLegend + 82 + fLegend}" y="${4 + fLegend - 1}" fill="var(--text-main)" font-size="${fLegend}" font-weight="700">Actual (A)</text>
    `;

    for (let i = 0; i <= 4; i++) {
      const y = padT + plotH - (plotH * i / 4);
      const tickV = maxV * i / 4;
      svg += `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="var(--border)" stroke-dasharray="2,2"/>`;
      svg += `<text x="${padL - 6}" y="${y + fAxis * 0.35}" text-anchor="end" fill="var(--text-main)" font-size="${fAxis}" font-weight="700">${fmtAxisTick(tickV)}</text>`;
    }

    categories.forEach((cat, i) => {
      const cx = padL + i * grpW + grpW / 2;
      const pV = Math.max(0, planArr[i] || 0);
      const aV = Math.max(0, actArr[i] || 0);
      const hP = (pV / maxV) * plotH;
      const hA = (aV / maxV) * plotH;
      const dIso = rawDates[i] || "";
      const clickAttr = dIso ? `style="cursor:pointer" onclick="openDateMaterialPopout('${dIso}')"` : "";

      svg += `<rect x="${cx - barW - 0.8}" y="${padT + plotH - hP}" width="${barW}" height="${hP}" fill="#17365d" rx="1.5" ${clickAttr}><title>${cat} Plan: ${fmtFn(pV)} (Click to drill down to Materials)</title></rect>`;
      svg += `<rect x="${cx + 0.8}" y="${padT + plotH - hA}" width="${barW}" height="${hA}" fill="#38bdf8" rx="1.5" ${clickAttr}><title>${cat} Actual: ${fmtFn(aV)} (Click to drill down to Materials)</title></rect>`;

      if (categories.length <= 12 && grpW >= 24) {
        if (pV > 0.005) {
          svg += `<text x="${cx - barW / 2 - 1}" y="${Math.max(padT + fValLbl, padT + plotH - hP - 3)}" text-anchor="middle" fill="var(--text-main)" font-size="${fValLbl}" font-weight="700">${fmtFn(pV)}</text>`;
        }
        if (aV > 0.005) {
          svg += `<text x="${cx + barW / 2 + 1}" y="${Math.max(padT + fValLbl, padT + plotH - hA - 3)}" text-anchor="middle" fill="#0369a1" font-size="${fValLbl}" font-weight="800">${fmtFn(aV)}</text>`;
        }
      }
      const rot = categories.length > 7 ? `transform="rotate(-32 ${cx} ${padT + plotH + fCat + 2})" text-anchor="end"` : `text-anchor="middle"`;
      svg += `<text x="${cx}" y="${padT + plotH + fCat + 3}" ${rot} ${clickAttr} fill="var(--text-main)" font-size="${fCat}" font-weight="700">${cat}</text>`;
    });

    svg += `</svg>`;
    box.innerHTML = svg;
  }

  function drawWeeklyRolloverGanttSVG(boxId: string, rows: any[], isVal: boolean, divUnit: number, fmtFn: (v: number) => string) {
    const box = document.getElementById(boxId);
    if (!box || box.clientWidth < 80) return;
    if (!rows.length) {
      box.innerHTML = `<div style="padding:20px;color:var(--text-muted)">No weekly rollover data for selected MF / Line filter.</div>`;
      return;
    }

    const w = box.clientWidth - 8;
    const h = box.clientHeight - 8;

    const gScale = Math.max(0.92, Math.min(1.18, Math.sqrt((w * h) / 145000) * (4.2 / Math.max(4, rows.length))));
    const fLeg = Math.round(Math.max(9.5, Math.min(11.5, 10 * gScale)));
    const fWk = Math.round(Math.max(10.5, Math.min(12.5, 11 * gScale)));
    const fRng = Math.round(Math.max(8.5, Math.min(10.5, 9 * gScale)));
    const fBar = Math.round(Math.max(9, Math.min(11, 9.5 * gScale)));
    const fAx = Math.round(Math.max(9, Math.min(11, 9.5 * gScale)));

    const padL = Math.max(88, Math.round(92 * gScale));
    const padR = 78;
    const padT = fLeg + 18;
    const padB = fAx + 14;
    const plotW = Math.max(120, w - padL - padR);
    const plotH = Math.max(80, h - padT - padB);

    const vals = rows.map(r => {
      const base = (isVal ? r.base_v : r.base_q) / divUnit;
      const roll = (isVal ? r.rollover_v : r.rollover_q) / divUnit;
      const plan = (isVal ? r.plan_v : r.plan_q) / divUnit;
      const act = (isVal ? r.act_v : r.act_q) / divUnit;
      const pva = plan > 0 ? (act / plan * 100) : (act > 0 ? 100 : 0);
      return { label: r.label, range: r.range || "", base, roll, plan, act, pva };
    });

    const rawMax = Math.max(1, ...vals.map(v => Math.max(v.plan, v.act))) * 1.18;
    const nice = computeNiceAxis(rawMax, 4);
    const maxX = nice.axisMax;

    const laneH = plotH / vals.length;
    const barH = Math.min(20, Math.max(10, laneH * 0.34));

    let svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" shape-rendering="geometricPrecision" text-rendering="geometricPrecision">`;
    svg += `
      <rect x="${padL}" y="4" width="${fLeg}" height="${fLeg}" fill="#17365d" rx="2"/>
      <text x="${padL + fLeg + 5}" y="${4 + fLeg - 1}" fill="var(--text-main)" font-size="${fLeg}" font-weight="700">Base Plan</text>
      <rect x="${padL + fLeg + 82}" y="4" width="${fLeg}" height="${fLeg}" fill="#f59e0b" stroke="#b45309" stroke-width="0.9" rx="2"/>
      <text x="${padL + fLeg + 88 + fLeg}" y="${4 + fLeg - 1}" fill="#b45309" font-size="${fLeg}" font-weight="800">Rollover Qty</text>
      <rect x="${padL + fLeg + 188}" y="4" width="${fLeg}" height="${fLeg}" fill="#0ea5e9" rx="2"/>
      <text x="${padL + fLeg + 194 + fLeg}" y="${4 + fLeg - 1}" fill="#0369a1" font-size="${fLeg}" font-weight="800">Actual</text>
    `;

    for (let i = 0; i <= 4; i++) {
      const x = padL + (plotW * i / 4);
      const tickV = maxX * i / 4;
      svg += `<line x1="${x}" y1="${padT}" x2="${x}" y2="${padT + plotH}" stroke="var(--border)" stroke-dasharray="2,2"/>`;
      svg += `<text x="${x}" y="${padT + plotH + fAx + 3}" text-anchor="middle" fill="var(--text-main)" font-size="${fAx}" font-weight="700">${fmtAxisTick(tickV)}</text>`;
    }

    vals.forEach((v, idx) => {
      const yTop = padT + idx * laneH;
      const cyPlan = yTop + laneH * 0.30;
      const cyAct = yTop + laneH * 0.68;

      if (idx % 2 === 1) {
        svg += `<rect x="${padL}" y="${yTop}" width="${plotW}" height="${laneH}" fill="rgba(148,163,184,0.08)"/>`;
      }
      svg += `<line x1="4" y1="${yTop + laneH}" x2="${w - 4}" y2="${yTop + laneH}" stroke="var(--border)" stroke-opacity="0.6"/>`;

      svg += `<text x="${padL - 10}" y="${yTop + laneH * 0.43}" text-anchor="end" fill="var(--text-main)" font-size="${fWk}" font-weight="900">${escHtml(v.label)}</text>`;
      svg += `<text x="${padL - 10}" y="${yTop + laneH * 0.72}" text-anchor="end" fill="var(--text-muted)" font-size="${fRng}" font-weight="700">${escHtml(v.range)}</text>`;

      const wBase = Math.min(plotW * 0.72, (v.base / maxX) * plotW);
      const wRoll = Math.min(plotW * 0.72 - wBase, (v.roll / maxX) * plotW);

      if (wBase > 0) {
        svg += `<rect x="${padL}" y="${cyPlan - barH / 2}" width="${wBase}" height="${barH}" fill="#17365d" rx="2">
          <title>${v.label} Base Plan: ${fmtFn(v.base)}</title>
        </rect>`;
        if (wBase >= 42) {
          svg += `<text x="${padL + wBase / 2}" y="${cyPlan + fBar * 0.35}" text-anchor="middle" fill="#ffffff" font-size="${fBar}" font-weight="800">${fmtFn(v.base)}</text>`;
        }
      }
      if (wRoll > 0) {
        const rBarW = Math.max(8, wRoll);
        svg += `<rect x="${padL + wBase}" y="${cyPlan - barH / 2}" width="${rBarW}" height="${barH}" fill="#f59e0b" stroke="#b45309" stroke-width="1" rx="2">
          <title>${v.label} Rollover Qty: +${fmtFn(v.roll)}</title>
        </rect>`;
        if (rBarW >= 42) {
          svg += `<text x="${padL + wBase + rBarW / 2}" y="${cyPlan + fBar * 0.35}" text-anchor="middle" fill="#0f172a" font-size="${fBar}" font-weight="900">+${fmtFn(v.roll)}</text>`;
        }
      }
      svg += `<text x="${padL + wBase + (wRoll > 0 ? Math.max(8, wRoll) : 0) + 6}" y="${cyPlan + fBar * 0.35}" fill="var(--text-main)" font-size="${fBar}" font-weight="800">P: ${fmtFn(v.plan)}${v.roll > 0 ? ' (+' + fmtFn(v.roll) + ')' : ''}</text>`;

      const wAct = Math.min(plotW * 0.72, (v.act / maxX) * plotW);
      const actColor = v.pva >= 95 ? "#10b981" : (v.pva >= 80 ? "#0ea5e9" : "#38bdf8");
      if (wAct > 0) {
        svg += `<rect x="${padL}" y="${cyAct - barH / 2}" width="${wAct}" height="${barH}" fill="${actColor}" rx="2">
          <title>${v.label} Actual: ${fmtFn(v.act)} (${v.pva.toFixed(1)}% PVA)</title>
        </rect>`;
      }
      svg += `<text x="${padL + wAct + 6}" y="${cyAct + fBar * 0.35}" fill="#0369a1" font-size="${fBar}" font-weight="800">A: ${fmtFn(v.act)}</text>`;

      if (v.pva > 0) {
        const pillW = Math.max(62, Math.round(66 * gScale));
        const pillH = Math.max(20, Math.round(22 * gScale));
        const pillBg = v.pva >= 95 ? "rgba(16,185,129,0.2)" : (v.pva >= 80 ? "rgba(245,158,11,0.2)" : "rgba(239,68,68,0.18)");
        const pillFg = v.pva >= 95 ? "#059669" : (v.pva >= 80 ? "#d97706" : "#dc2626");
        svg += `<rect x="${w - padR + 8}" y="${yTop + laneH * 0.5 - pillH / 2}" width="${pillW}" height="${pillH}" fill="${pillBg}" rx="10"/>`;
        svg += `<text x="${w - padR + 8 + pillW / 2}" y="${yTop + laneH * 0.5 + fBar * 0.35}" text-anchor="middle" fill="${pillFg}" font-size="${fBar}" font-weight="900">${v.pva.toFixed(1)}%</text>`;
      }
    });

    svg += `</svg>`;
    box.innerHTML = svg;
  }

  function renderDailyExecutiveUpdate() {
    const deu = DATA?.daily_exec;
    if (!deu) return;

    renderCalloutList();

    const isVal = STATE.deuUnit === "VAL";
    const fmtMetric = (v: number) => isVal ? fmtVal(v) : fmtQty(v);
    const divUnit = !isVal ? 1 : (STATE.scale === "M" ? 1e6 : (STATE.scale === "CR" ? 1e7 : (STATE.scale === "L" ? 1e5 : 1)));
    const fmtChartLbl = (v: number) => isVal ? Number(v).toFixed(1) : fmtQty(v);
    const selDate = STATE.selectedDate || deu.cutoff_date || "";

    const filteredPartDaily = (deu.part_daily || []).filter((r: any) =>
      (!selDate || r.date <= selDate) && matchesMFAndLine(r.mf, r.line)
    );

    const plantMap: Record<string, any> = {};
    filteredPartDaily.forEach((r: any) => {
      if (!plantMap[r.date]) {
        plantMap[r.date] = { date: r.date, short: r.short, plan_q: 0, act_q: 0, plan_v: 0, act_v: 0 };
      }
      plantMap[r.date].plan_q += r.plan_q;
      plantMap[r.date].act_q += r.act_q;
      plantMap[r.date].plan_v += r.plan_v;
      plantMap[r.date].act_v += r.act_v;
    });
    const pRows = Object.values(plantMap).sort((a: any, b: any) => a.date.localeCompare(b.date));

    const tbP = document.getElementById("tb-deu-plant");
    const tfP = document.getElementById("tf-deu-plant");
    if (tbP && tfP) {
      tbP.innerHTML = "";
      let totP = 0, totA = 0;
      pRows.forEach((r: any) => {
        const pv = isVal ? r.plan_v : r.plan_q;
        const av = isVal ? r.act_v : r.act_q;
        const diff = av - pv;
        const pva = pv > 0 ? (av / pv * 100) : (av > 0 ? 100 : 0);
        totP += pv;
        totA += av;
        const stCol = getPlanActualColor(av, pv);
        const stPill = getPlanActualBadgeClass(av, pv);
        tbP.innerHTML += `
          <tr>
            <td><span class="clickable-cell" onclick="openDateMaterialPopout('${r.date}')" title="Drill down to Materials on ${escHtml(r.short)}">${escHtml(r.short)}</span></td>
            <td class="num">${fmtMetric(pv)}</td>
            <td class="num" style="font-weight:800;color:${stCol}">${fmtMetric(av)}</td>
            <td class="num" style="color:${stCol};font-weight:800">${diff >= 0 ? '+' : ''}${fmtMetric(diff)}</td>
            <td class="num"><span class="pill ${stPill}">${pva.toFixed(1)}%</span></td>
            <td class="center"><button class="btn-log" onclick="openDateMaterialPopout('${r.date}')">Materials</button></td>
          </tr>
        `;
      });
      const totDiff = totA - totP;
      const totPva = totP > 0 ? (totA / totP * 100) : 0;
      tfP.innerHTML = `
        <tr>
          <td>TOTAL</td>
          <td class="num">${fmtMetric(totP)}</td>
          <td class="num">${fmtMetric(totA)}</td>
          <td class="num" style="color:${totDiff >= 0 ? 'var(--green)' : 'var(--red)'}">${totDiff >= 0 ? '+' : ''}${fmtMetric(totDiff)}</td>
          <td class="num">${totPva.toFixed(1)}%</td>
          <td></td>
        </tr>
      `;

      drawPlantCummDeltaSVG(
        "chart-deu-plant",
        pRows.map((r: any) => ({
          date: r.date,
          short: r.short,
          plan: (isVal ? r.plan_v : r.plan_q) / divUnit,
          act: (isVal ? r.act_v : r.act_q) / divUnit,
        })),
        fmtChartLbl
      );
      drawGroupedBarSVG(
        "chart-deu-plant-daily",
        pRows.map((r: any) => r.short),
        pRows.map((r: any) => (isVal ? r.plan_v : r.plan_q) / divUnit),
        pRows.map((r: any) => (isVal ? r.act_v : r.act_q) / divUnit),
        fmtChartLbl,
        false,
        pRows.map((r: any) => r.date)
      );
    }

    const wkParts = (deu.week_parts || []).filter((r: any) => matchesMFAndLine(r.mf, r.line));
    const wkAggMap: Record<number, any> = {};
    wkParts.forEach((r: any) => {
      if (!wkAggMap[r.week_no]) {
        wkAggMap[r.week_no] = {
          week_no: r.week_no, label: r.label, range: r.range,
          base_q: 0, rollover_q: 0, plan_q: 0, act_q: 0,
          base_v: 0, rollover_v: 0, plan_v: 0, act_v: 0,
        };
      }
      const g = wkAggMap[r.week_no];
      g.base_q += r.base_q; g.rollover_q += r.rollover_q; g.plan_q += r.plan_q; g.act_q += r.act_q;
      g.base_v += r.base_v; g.rollover_v += r.rollover_v; g.plan_v += r.plan_v; g.act_v += r.act_v;
    });
    const wRows = Object.values(wkAggMap).sort((a: any, b: any) => a.week_no - b.week_no);

    const tbW = document.getElementById("tb-deu-week");
    const tfW = document.getElementById("tf-deu-week");
    if (tbW && tfW) {
      tbW.innerHTML = "";
      let wTotBase = 0, wTotRoll = 0, wTotP = 0, wTotA = 0;
      wRows.forEach((r: any) => {
        const bv = isVal ? r.base_v : r.base_q;
        const rv = isVal ? r.rollover_v : r.rollover_q;
        const pv = isVal ? r.plan_v : r.plan_q;
        const av = isVal ? r.act_v : r.act_q;
        const diff = av - pv;
        const pva = pv > 0 ? (av / pv * 100) : (av > 0 ? 100 : 0);
        wTotBase += bv;
        wTotRoll += rv;
        wTotP += pv;
        wTotA += av;
        tbW.innerHTML += `
          <tr>
            <td style="font-weight:800;color:var(--blue)">${escHtml(r.label)} <span style="font-size:9px;color:var(--text-muted);font-weight:600">${escHtml(r.range || "")}</span></td>
            <td class="num">${fmtMetric(bv)}</td>
            <td class="num" style="color:${rv > 0 ? 'var(--orange)' : 'var(--text-muted)'};font-weight:800">${rv > 0 ? '+' : ''}${fmtMetric(rv)}</td>
            <td class="num" style="font-weight:800;color:var(--blue)">${fmtMetric(pv)}</td>
            <td class="num" style="font-weight:800">${fmtMetric(av)}</td>
            <td class="num" style="color:${diff >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:700">${diff >= 0 ? '+' : ''}${fmtMetric(diff)}</td>
            <td class="num"><span class="pill ${pva >= 95 ? 'green' : (pva >= 80 ? 'amber' : 'red')}">${pva.toFixed(1)}%</span></td>
          </tr>
        `;
      });
      const wDiff = wTotA - wTotP;
      const wPva = wTotP > 0 ? (wTotA / wTotP * 100) : 0;
      tfW.innerHTML = `
        <tr>
          <td>TOTAL</td>
          <td class="num">${fmtMetric(wTotBase)}</td>
          <td class="num" style="color:var(--orange)">+${fmtMetric(wTotRoll)}</td>
          <td class="num" style="color:var(--blue)">${fmtMetric(wTotP)}</td>
          <td class="num">${fmtMetric(wTotA)}</td>
          <td class="num" style="color:${wDiff >= 0 ? 'var(--green)' : 'var(--red)'}">${wDiff >= 0 ? '+' : ''}${fmtMetric(wDiff)}</td>
          <td class="num">${wPva.toFixed(1)}%</td>
        </tr>
      `;

      drawWeeklyRolloverGanttSVG("chart-deu-week", wRows, isVal, divUnit, fmtChartLbl);
    }

    const mfDefs = [
      { code: "M1", domId: "M1", forceQty: false },
      { code: "M2", domId: "M2", forceQty: false },
      { code: "M3", domId: "M3", forceQty: false },
      { code: "M/C", domId: "MC", forceQty: true },
    ];

    mfDefs.forEach(md => {
      const useVal = isVal && !md.forceQty;
      const mfDiv = !useVal ? 1 : divUnit;
      const fmtMf = (v: number) => useVal ? fmtVal(v) : fmtQty(v);
      const fmtMfBar = (v: number) => useVal ? Number(v).toFixed(1) : fmtQty(v);

      const mfDateMap: Record<string, any> = {};
      filteredPartDaily
        .filter((x: any) => x.mf === md.code)
        .forEach((x: any) => {
          if (!mfDateMap[x.date]) {
            mfDateMap[x.date] = { date: x.date, short: x.short, plan_q: 0, act_q: 0, plan_v: 0, act_v: 0 };
          }
          mfDateMap[x.date].plan_q += x.plan_q;
          mfDateMap[x.date].act_q += x.act_q;
          mfDateMap[x.date].plan_v += x.plan_v;
          mfDateMap[x.date].act_v += x.act_v;
        });
      const rows = Object.values(mfDateMap).sort((a: any, b: any) => a.date.localeCompare(b.date));

      const tb = document.getElementById("tb-deu-mf-" + md.domId);
      const tf = document.getElementById("tf-deu-mf-" + md.domId);
      const badge = document.getElementById("badge-deu-" + md.domId);

      let totP = 0, totA = 0;
      if (tb && tf) {
        tb.innerHTML = "";
        rows.forEach((r: any) => {
          const pv = useVal ? r.plan_v : r.plan_q;
          const av = useVal ? r.act_v : r.act_q;
          const diff = av - pv;
          const pva = pv > 0 ? (av / pv * 100) : (av > 0 ? 100 : 0);
          totP += pv;
          totA += av;
          const mfCol = getPlanActualColor(av, pv);
          const mfPill = getPlanActualBadgeClass(av, pv);
          tb.innerHTML += `
            <tr>
              <td><span class="clickable-cell" onclick="openDateMaterialPopout('${r.date}')" title="Drill down to Materials on ${escHtml(r.short)}">${escHtml(r.short)}</span></td>
              <td class="num">${fmtMf(pv)}</td>
              <td class="num" style="font-weight:800;color:${mfCol}">${fmtMf(av)}</td>
              <td class="num" style="color:${mfCol};font-weight:800">${diff >= 0 ? '+' : ''}${fmtMf(diff)}</td>
              <td class="num"><span class="pill ${mfPill}">${pva.toFixed(1)}%</span></td>
            </tr>
          `;
        });
        const totD = totA - totP;
        const totPva = totP > 0 ? (totA / totP * 100) : (totA > 0 ? 100 : 0);
        tf.innerHTML = `
          <tr>
            <td>TOTAL</td>
            <td class="num">${fmtMf(totP)}</td>
            <td class="num">${fmtMf(totA)}</td>
            <td class="num" style="color:${totD >= 0 ? 'var(--green)' : 'var(--red)'}">${totD >= 0 ? '+' : ''}${fmtMf(totD)}</td>
            <td class="num">${totPva.toFixed(1)}%</td>
          </tr>
        `;
        if (badge) {
          badge.textContent = `PVA: ${totPva.toFixed(1)}%`;
          badge.className = `pill ${totPva >= 95 ? 'green' : (totPva >= 80 ? 'amber' : 'red')}`;
        }
      }

      drawGroupedBarSVG(
        "chart-deu-mf-" + md.domId,
        rows.map((r: any) => r.short),
        rows.map((r: any) => (useVal ? r.plan_v : r.plan_q) / mfDiv),
        rows.map((r: any) => (useVal ? r.act_v : r.act_q) / mfDiv),
        fmtMfBar,
        true,
        rows.map((r: any) => r.date)
      );
    });

    const snap = computeMetricsForSelectedDate();
    const filteredParts = snap.parts.filter((r: any) => matchesMFAndLine(r.mf, r.line));
    const mfMap: Record<string, any> = {};
    filteredParts.forEach((r: any) => {
      if (!mfMap[r.mf]) {
        mfMap[r.mf] = { mf: r.mf, is_machining: r.is_machining, delta_day_q: 0, delta_cumm_q: 0, delta_cumm_v: 0 };
      }
      mfMap[r.mf].delta_day_q += r.delta_day_q;
      mfMap[r.mf].delta_cumm_q += r.delta_cumm_q;
      mfMap[r.mf].delta_cumm_v += r.delta_cumm_v;
    });
    const mfSummaryList = Object.values(mfMap);

    const tb4m = document.getElementById("tb-deu-4m-strip");
    if (tb4m) {
      tb4m.innerHTML = "";
      mfSummaryList.forEach((g: any) => {
        const mfDevs = DEV_LIST.filter(d => d["Mini Factory"] === g.mf);
        const mfKey = `MF::${g.mf}::ALL`;

        if (mfDevs.length === 0) {
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td style="font-weight:800">${escHtml(g.mf)}</td>
            <td class="num" style="color:${g.delta_day_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:700">${g.delta_day_q >= 0 ? '+' : ''}${fmtQty(g.delta_day_q)}</td>
            <td class="num" style="color:${g.delta_cumm_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${g.delta_cumm_q >= 0 ? '+' : ''}${fmtQty(g.delta_cumm_q)}</td>
            <td class="num" style="color:${g.delta_cumm_v >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${g.is_machining ? '--' : ((g.delta_cumm_v >= 0 ? '+' : '') + fmtVal(g.delta_cumm_v))}</td>
            <td class="center">--</td>
            <td class="wrap-cell" style="color:var(--text-muted)">--</td>
            <td class="wrap-cell" style="color:var(--text-muted)">--</td>
            <td>--</td>
            <td>--</td>
            <td class="center">--</td>
            <td class="center">--</td>
            <td class="center">
              <button class="btn-log" onclick="openNew4MModal('${mfKey}', 'MF', '${g.mf.replace(/'/g, "\\'")}', 'ALL', 'Mini Factory Summary')">+ Add 4M</button>
            </td>
          `;
          tb4m.appendChild(tr);
        } else {
          mfDevs.forEach((dev, idx) => {
            const m4Badge = dev["4M Category"]
              ? `<span class="m4-badge m4-${escHtml(dev["4M Category"])}">${escHtml(dev["4M Category"])}</span>`
              : `--`;
            const recBadge = dev["Recoverable"] === "Yes"
              ? `<span class="rec-yes">Yes</span>`
              : (dev["Recoverable"] === "No" ? `<span class="rec-no">No</span>` : `--`);
            const escVal = dev["Escalation"] && dev["Escalation"] !== "None"
              ? `<span class="esc-badge">${escHtml(dev["Escalation"])}</span>`
              : `<span class="esc-none">None</span>`;
            const partTag = dev["Product Number"] && dev["Product Number"] !== "ALL"
              ? `<div style="font-size:9.5px;color:var(--blue);font-weight:700">[Part: ${escHtml(dev["Product Number"])}]</div>`
              : "";

            const tr = document.createElement("tr");
            tr.innerHTML = `
              <td style="font-weight:800">${idx === 0 ? escHtml(g.mf) : `<span style="color:var(--text-muted)">↳ ${escHtml(g.mf)} (#${idx + 1})</span>`}</td>
              <td class="num" style="color:${g.delta_day_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:700">${idx === 0 ? ((g.delta_day_q >= 0 ? '+' : '') + fmtQty(g.delta_day_q)) : ''}</td>
              <td class="num" style="color:${g.delta_cumm_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${idx === 0 ? ((g.delta_cumm_q >= 0 ? '+' : '') + fmtQty(g.delta_cumm_q)) : ''}</td>
              <td class="num" style="color:${g.delta_cumm_v >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${idx === 0 ? (g.is_machining ? '--' : ((g.delta_cumm_v >= 0 ? '+' : '') + fmtVal(g.delta_cumm_v))) : ''}</td>
              <td class="center">${m4Badge}</td>
              <td class="wrap-cell">${partTag}${escHtml(dev["Issues"] || "--")}</td>
              <td class="wrap-cell">${escHtml(dev["Action Taken"] || "--")}</td>
              <td>${escHtml(dev["Responsible"] || "--")}</td>
              <td style="white-space:nowrap">${escHtml(dev["Target Date"] || "--")}</td>
              <td class="center">${recBadge}</td>
              <td class="center">${escVal}</td>
              <td class="center" style="white-space:nowrap">
                <button class="btn-edit" onclick="openEdit4MModal('${escHtml(dev.Entry_ID)}')">Edit</button>
                <button class="btn-log" onclick="openNew4MModal('${mfKey}', 'MF', '${g.mf.replace(/'/g, "\\'")}', 'ALL', 'Mini Factory Summary')">+4M</button>
              </td>
            `;
            tb4m.appendChild(tr);
          });
        }
      });
    }
  }

  function downloadDailyExecSnapshotImage() {
    const snap = computeMetricsForSelectedDate();
    const filteredParts = snap.parts.filter((r: any) => matchesMFAndLine(r.mf, r.line));

    const prevMode = STATE.deuViewMode;
    if (prevMode === "TABLE") {
      setDEUViewMode("BOTH");
    }

    const W = 2000;
    const halfW = (W - 60) / 2;

    const svgIds = [
      { id: "chart-deu-plant", title: "1A. PLANT LEVEL — CUMULATIVE PLAN, ACTUAL & DELTA", w: halfW - 12, h: 220 },
      { id: "chart-deu-plant-daily", title: "1B. PLANT LEVEL — DAILY PLAN vs ACTUAL", w: halfW - 12, h: 220 },
      { id: "chart-deu-week", title: "2. WEEK-WISE CRM ROLLOVER GANTT (BASE + ROLLOVER vs ACTUAL)", w: halfW - 12, h: 280 },
      { id: "chart-deu-mf-M1", title: "3A. MF1 (M1) — DATE-WISE PLAN vs ACTUAL", w: halfW - 12, h: 245 },
      { id: "chart-deu-mf-M2", title: "3B. MF2 (M2) — DATE-WISE PLAN vs ACTUAL", w: halfW - 12, h: 245 },
      { id: "chart-deu-mf-M3", title: "3C. MF3 (M3) — DATE-WISE PLAN vs ACTUAL", w: halfW - 12, h: 245 },
      { id: "chart-deu-mf-MC", title: "3D. MACHINING (M/C) — DATE-WISE PLAN vs ACTUAL (NOS)", w: halfW - 12, h: 245 },
    ];

    function svgToImage(selector: string, targetW: number, targetH: number): Promise<HTMLImageElement | null> {
      return new Promise(resolve => {
        const el = document.querySelector("#" + selector + " svg") as SVGElement | null;
        if (!el) return resolve(null);
        const origW = Number(el.getAttribute("width")) || el.clientWidth || targetW;
        const origH = Number(el.getAttribute("height")) || el.clientHeight || targetH;
        const clone = el.cloneNode(true) as SVGElement;
        clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
        clone.setAttribute("viewBox", `0 0 ${origW} ${origH}`);
        clone.setAttribute("width", String(Math.round(targetW * 3)));
        clone.setAttribute("height", String(Math.round(targetH * 3)));
        clone.setAttribute("preserveAspectRatio", "xMidYMid meet");

        const bgRect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        bgRect.setAttribute("x", "0");
        bgRect.setAttribute("y", "0");
        bgRect.setAttribute("width", String(origW));
        bgRect.setAttribute("height", String(origH));
        bgRect.setAttribute("fill", "#ffffff");
        clone.insertBefore(bgRect, clone.firstChild);

        clone.querySelectorAll("text").forEach(t => {
          const curFill = t.getAttribute("fill") || "#0f172a";
          t.setAttribute("fill", curFill.includes("var(--text-muted)") ? "#334155" : (curFill.includes("var(--text-main)") ? "#0f172a" : curFill));
          t.setAttribute("font-family", "Arial, Helvetica, sans-serif");
          const curSz = parseFloat(t.getAttribute("font-size") || "10");
          t.setAttribute("font-size", String(Math.max(9.5, curSz * 1.05)));
        });

        const markup = new XMLSerializer().serializeToString(clone)
          .replace(/var\(--text-main\)/g, "#0f172a")
          .replace(/var\(--text-muted\)/g, "#334155")
          .replace(/var\(--border\)/g, "#cbd5e1")
          .replace(/var\(--bg-panel\)/g, "#ffffff")
          .replace(/var\(--bg-card\)/g, "#f8fafc");

        const dataUri = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(markup);
        const im = new Image();
        im.onload = () => resolve(im);
        im.onerror = () => resolve(null);
        im.src = dataUri;
      });
    }

    Promise.all(svgIds.map(s => svgToImage(s.id, s.w, s.h))).then(images => {
      if (prevMode === "TABLE") setDEUViewMode("TABLE");

      const mfDeltaMap: Record<string, any> = {};
      filteredParts.forEach((r: any) => {
        if (!mfDeltaMap[r.mf]) mfDeltaMap[r.mf] = { mf: r.mf, is_mach: r.is_machining, dq: 0, cq: 0, cv: 0 };
        mfDeltaMap[r.mf].dq += r.delta_day_q;
        mfDeltaMap[r.mf].cq += r.delta_cumm_q;
        mfDeltaMap[r.mf].cv += r.delta_cumm_v;
      });

      function wrapTxt(ctx: CanvasRenderingContext2D, text: string, maxW: number) {
        const words = String(text || "--").split(/\s+/);
        const lines: string[] = [];
        let cur = "";
        words.forEach(w => {
          const test = cur ? cur + " " + w : w;
          if (ctx.measureText(test).width > maxW && cur) { lines.push(cur); cur = w; }
          else cur = test;
        });
        if (cur) lines.push(cur);
        return lines.length ? lines : ["--"];
      }

      const mCanvas = document.createElement("canvas");
      const mCtx = mCanvas.getContext("2d")!;
      mCtx.font = "13px Arial, sans-serif";

      const m4Rows: any[] = [];
      Object.values(mfDeltaMap).forEach((g: any) => {
        const devs = DEV_LIST.filter(d => d["Mini Factory"] === g.mf);
        if (!devs.length) {
          m4Rows.push({
            mf: g.mf, dq: (g.dq >= 0 ? "+" : "") + fmtQty(g.dq),
            cq: (g.cq >= 0 ? "+" : "") + fmtQty(g.cq),
            cv: g.is_mach ? "--" : ((g.cv >= 0 ? "+" : "") + fmtVal(g.cv)),
            cat: "--", iss: ["--"], act: ["--"], resp: "--", tgt: "--", rec: "--", esc: "--", rowH: 32,
          });
        } else {
          devs.forEach((d, idx) => {
            const issL = wrapTxt(mCtx, d["Issues"] || "--", 420);
            const actL = wrapTxt(mCtx, d["Action Taken"] || "--", 470);
            const rH = Math.max(32, Math.max(issL.length, actL.length) * 18 + 14);
            m4Rows.push({
              mf: idx === 0 ? g.mf : `↳ ${g.mf}`,
              dq: idx === 0 ? ((g.dq >= 0 ? "+" : "") + fmtQty(g.dq)) : "",
              cq: idx === 0 ? ((g.cq >= 0 ? "+" : "") + fmtQty(g.cq)) : "",
              cv: idx === 0 ? (g.is_mach ? "--" : ((g.cv >= 0 ? "+" : "") + fmtVal(g.cv))) : "",
              cat: d["4M Category"] || "--", iss: issL, act: actL,
              resp: d["Responsible"] || "--", tgt: d["Target Date"] || "--",
              rec: d["Recoverable"] || "--", esc: d["Escalation"] || "None", rowH: rH,
            });
          });
        }
      });

      const coRows = (CALLOUT_NOTES || []).map(n => {
        const lines = wrapTxt(mCtx, `[${n.section}] ${n.text}`, W - 110);
        return { lines, h: Math.max(24, lines.length * 16 + 8) };
      });
      const coBlockH = coRows.length ? (30 + coRows.reduce((a, b) => a + b.h, 0)) : 0;

      const hdrH = 64;
      const r1Y = hdrH + 14;
      const r1H = 440;
      const bannerY = r1Y + r1H + 14;
      const mfRow1Y = bannerY + 34;
      const mfCardH = 290;
      const mfRow2Y = mfRow1Y + mfCardH + 12;
      const m4StartY = mfRow2Y + mfCardH + 14;
      const m4H = 60 + m4Rows.reduce((s, r) => s + r.rowH, 0);
      const coStartY = m4StartY + m4H + 12;
      const H = coStartY + coBlockH + 24;

      const dpr = 4;
      const canvas = document.createElement("canvas");
      canvas.width = W * dpr;
      canvas.height = H * dpr;
      const ctx = canvas.getContext("2d")!;
      ctx.scale(dpr, dpr);
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";

      ctx.fillStyle = "#f1f5f9";
      ctx.fillRect(0, 0, W, H);

      ctx.fillStyle = "#17365d";
      ctx.fillRect(0, 0, W, hdrH);
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 23px Arial, sans-serif";
      ctx.fillText("DAILY EXECUTIVE UPDATE — PLANT, WEEK ROLLOVER & MINI FACTORY VIEW", 24, 31);
      ctx.font = "13.5px Arial, sans-serif";
      ctx.fillStyle = "#cbd5e1";
      const mfBannerLabel = STATE.mf === "ALL" ? "ALL MINI FACTORIES (MF1, MF2, MF3, Machining)" : `MINI FACTORY: ${STATE.mf}`;
      const lineBannerLabel = STATE.line === "ALL" ? "ALL LINES" : `LINE: ${STATE.line}`;
      ctx.fillText(
        `Selected Date: ${snap.displayDate}   |   ${mfBannerLabel}   |   ${lineBannerLabel}   |   Metric: ${STATE.deuUnit === "VAL" ? "Value (" + scaleUnitLabel() + ")" : "Quantity (Nos)"}   |   Working: ${snap.elapsedWorkDays}/${snap.totWorkDays} (${snap.prorataPct}%)`,
        24, 52
      );

      function drawChartCard(x: number, y: number, cw: number, ch: number, title: string, im: HTMLImageElement | null, hdrColor = "#17365d", chartId = "") {
        ctx.fillStyle = "#ffffff"; ctx.fillRect(x, y, cw, ch);
        ctx.strokeStyle = "#cbd5e1"; ctx.lineWidth = 1.2; ctx.strokeRect(x, y, cw, ch);
        ctx.fillStyle = hdrColor; ctx.fillRect(x, y, cw, 28);
        ctx.fillStyle = "#ffffff"; ctx.font = "bold 12.5px Arial, sans-serif";
        ctx.fillText(title, x + 12, y + 19);
        const hooked = chartId ? (CALLOUT_NOTES || []).filter(n => n.section === chartId) : [];
        const coStripH = hooked.length > 0 ? 24 : 0;
        if (im) ctx.drawImage(im, x + 6, y + 30, cw - 12, ch - 34 - coStripH);
        if (hooked.length > 0) {
          const coTxt = hooked.map(h => h.text).join(" | ");
          ctx.fillStyle = "#fff7ed";
          ctx.fillRect(x + 6, y + ch - 26, cw - 12, 22);
          ctx.strokeStyle = "#ea580c";
          ctx.strokeRect(x + 6, y + ch - 26, cw - 12, 22);
          ctx.fillStyle = "#9a3412";
          ctx.font = "bold 11px Arial, sans-serif";
          ctx.fillText("📌 Callout: " + coTxt.slice(0, 125), x + 12, y + ch - 11);
        }
      }

      const subCardH = Math.floor((r1H - 8) / 2);
      drawChartCard(24, r1Y, halfW, subCardH, svgIds[0].title, images[0], "#17365d", svgIds[0].id);
      drawChartCard(24, r1Y + subCardH + 8, halfW, subCardH, svgIds[1].title, images[1], "#0284c7", svgIds[1].id);
      drawChartCard(24 + halfW + 12, r1Y, halfW, r1H, svgIds[2].title, images[2], "#0f766e", svgIds[2].id);

      ctx.fillStyle = "#17365d"; ctx.fillRect(24, bannerY, W - 48, 28);
      ctx.fillStyle = "#ffffff"; ctx.font = "bold 13.5px Arial, sans-serif";
      ctx.fillText(`3. MINI FACTORY DATE-WISE PLAN vs ACTUAL  [${mfBannerLabel} • ${lineBannerLabel}]`, 36, bannerY + 19);

      drawChartCard(24, mfRow1Y, halfW, mfCardH, svgIds[3].title, images[3], "#1d4ed8", svgIds[3].id);
      drawChartCard(24 + halfW + 12, mfRow1Y, halfW, mfCardH, svgIds[4].title, images[4], "#059669", svgIds[4].id);
      drawChartCard(24, mfRow2Y, halfW, mfCardH, svgIds[5].title, images[5], "#7c3aed", svgIds[5].id);
      drawChartCard(24 + halfW + 12, mfRow2Y, halfW, mfCardH, svgIds[6].title, images[6], "#d97706", svgIds[6].id);

      let y4 = m4StartY;
      const fullW = W - 48;
      ctx.fillStyle = "#1e293b"; ctx.fillRect(24, y4, fullW, 30);
      ctx.fillStyle = "#ffffff"; ctx.font = "bold 13.5px Arial, sans-serif";
      ctx.fillText("MINI FACTORY 4M DEVIATION, ROOT CAUSE, ESCALATION & RECOVERABILITY REMARKS", 36, y4 + 20);
      y4 += 30;

      const cols = [
        { lbl: "Mini Factory", x: 24 },
        { lbl: "Date Delta", x: 155 },
        { lbl: "Cumm Delta", x: 265 },
        { lbl: "Delta Val", x: 380 },
        { lbl: "4M", x: 495 },
        { lbl: "Issues (Root Cause)", x: 585 },
        { lbl: "Action Taken", x: 1025 },
        { lbl: "Responsible", x: 1515 },
        { lbl: "Target Date", x: 1665 },
        { lbl: "Rec.", x: 1785 },
        { lbl: "Escalation", x: 1860 },
      ];
      ctx.fillStyle = "#e2e8f0"; ctx.fillRect(24, y4, fullW, 28);
      ctx.fillStyle = "#0f172a"; ctx.font = "bold 12.5px Arial, sans-serif";
      cols.forEach(c => ctx.fillText(c.lbl, c.x + 8, y4 + 19));
      y4 += 28;

      m4Rows.forEach((row, idx) => {
        ctx.fillStyle = idx % 2 === 0 ? "#ffffff" : "#f8fafc";
        ctx.fillRect(24, y4, fullW, row.rowH);
        ctx.strokeStyle = "#cbd5e1"; ctx.strokeRect(24, y4, fullW, row.rowH);

        ctx.fillStyle = "#0f172a"; ctx.font = "bold 12.5px Arial, sans-serif";
        ctx.fillText(row.mf, cols[0].x + 8, y4 + 20);
        ctx.fillStyle = row.dq.startsWith("-") ? "#dc2626" : "#059669";
        ctx.fillText(row.dq, cols[1].x + 8, y4 + 20);
        ctx.fillStyle = row.cq.startsWith("-") ? "#dc2626" : "#059669";
        ctx.fillText(row.cq, cols[2].x + 8, y4 + 20);
        ctx.fillStyle = row.cv.startsWith("-") ? "#dc2626" : "#059669";
        ctx.fillText(row.cv, cols[3].x + 8, y4 + 20);

        ctx.fillStyle = row.cat === "Machine" ? "#dc2626" : (row.cat === "Material" ? "#d97706" : "#2563eb");
        ctx.fillText(row.cat, cols[4].x + 8, y4 + 20);

        ctx.fillStyle = "#0f172a"; ctx.font = "12.5px Arial, sans-serif";
        row.iss.forEach((ln: string, li: number) => ctx.fillText(ln, cols[5].x + 8, y4 + 19 + li * 17));
        row.act.forEach((ln: string, li: number) => ctx.fillText(ln, cols[6].x + 8, y4 + 19 + li * 17));
        ctx.fillText(row.resp, cols[7].x + 8, y4 + 20);
        ctx.fillText(row.tgt, cols[8].x + 8, y4 + 20);
        ctx.font = "bold 12.5px Arial, sans-serif";
        ctx.fillStyle = row.rec === "No" ? "#dc2626" : "#059669";
        ctx.fillText(row.rec, cols[9].x + 8, y4 + 20);
        ctx.fillStyle = (row.esc && row.esc !== "None" && row.esc !== "--") ? "#dc2626" : "#475569";
        ctx.fillText(row.esc, cols[10].x + 8, y4 + 20);

        y4 += row.rowH;
      });

      if (coRows.length > 0) {
        let yc = coStartY;
        ctx.fillStyle = "#17365d"; ctx.fillRect(24, yc, fullW, 28);
        ctx.fillStyle = "#ffffff"; ctx.font = "bold 12.5px Arial, sans-serif";
        ctx.fillText("EXECUTIVE CALLOUT NOTES", 36, yc + 18);
        yc += 28;
        coRows.forEach((cr, idx) => {
          ctx.fillStyle = idx % 2 === 0 ? "#ffffff" : "#f8fafc";
          ctx.fillRect(24, yc, fullW, cr.h);
          ctx.strokeStyle = "#cbd5e1"; ctx.strokeRect(24, yc, fullW, cr.h);
          ctx.fillStyle = "#0f172a"; ctx.font = "12px Arial, sans-serif";
          cr.lines.forEach((ln, li) => ctx.fillText(ln, 36, yc + 16 + li * 16));
          yc += cr.h;
        });
      }

      const a = document.createElement("a");
      a.download = `Daily_Executive_Update_${snap.selDate || "Snapshot"}.png`;
      a.href = canvas.toDataURL("image/png");
      a.click();
    });
  }
  function populateMPMonthDropdown(preferredMonth: string | null) {
    const mp = DATA?.manpower;
    const selMo = document.getElementById("sel-mp-month") as HTMLSelectElement | null;
    const selYr = document.getElementById("sel-mp-year") as HTMLSelectElement | null;
    if (!selMo || !mp) return;
    const yrVal = selYr ? selYr.value : "ALL";
    const allDates = mp.dates || [];
    const moList = sortedUniqueMonths(allDates, yrVal);
    selMo.innerHTML = "";
    moList.forEach(ym => {
      const opt = document.createElement("option");
      opt.value = ym;
      opt.textContent = formatYMDisplay(ym);
      selMo.appendChild(opt);
    });
    if (preferredMonth && moList.includes(preferredMonth)) {
      selMo.value = preferredMonth;
    } else if (mp.default_month && moList.includes(mp.default_month)) {
      selMo.value = mp.default_month;
    } else if (moList.length > 0) {
      selMo.value = moList[moList.length - 1];
    }
  }

  function sortedUniqueMonths(dateList: any[], yrFilter: string) {
    const s = new Set<string>();
    (dateList || []).forEach(d => {
      if (!d.month) return;
      if (!yrFilter || yrFilter === "ALL" || d.year === yrFilter) s.add(d.month);
    });
    return Array.from(s).sort();
  }

  function formatYMDisplay(ym: string) {
    const parts = String(ym || "").split("-");
    if (parts.length !== 2) return ym;
    const mNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const mi = parseInt(parts[1], 10) - 1;
    return `${mNames[mi] || parts[1]} ${parts[0]}`;
  }

  function onMPYearChange() {
    populateMPMonthDropdown(null);
    renderManpowerTab();
  }

  function setMPGraphVisible(vis: boolean) {
    STATE.mpGraphVisible = Boolean(vis);
    document.getElementById("btn-mp-graph-show")?.classList.toggle("active", STATE.mpGraphVisible);
    document.getElementById("btn-mp-graph-hide")?.classList.toggle("active", !STATE.mpGraphVisible);
    const body = document.getElementById("mp-cumm-graph-body");
    if (body) body.style.display = STATE.mpGraphVisible ? "block" : "none";
    if (STATE.mpGraphVisible) setTimeout(() => renderManpowerTab(), 30);
  }

  function setMPDisplayMode(mode: string) {
    STATE.mpDisplay = mode;
    document.getElementById("btn-mp-both")?.classList.toggle("active", mode === "BOTH");
    document.getElementById("btn-mp-cnt")?.classList.toggle("active", mode === "CNT");
    document.getElementById("btn-mp-pct")?.classList.toggle("active", mode === "PCT");
    renderManpowerTab();
  }

  function setMPWatchlistMode(mode: string) {
    STATE.mpWatchlist = mode;
    document.getElementById("btn-mp-wl-chronic")?.classList.toggle("active", mode === "CHRONIC");
    document.getElementById("btn-mp-wl-all")?.classList.toggle("active", mode === "ALL");
    renderManpowerTab();
  }

  function fmtMPMetric(cnt: number, sched: number) {
    const pct = sched > 0 ? (cnt / sched * 100).toFixed(1) + "%" : "0.0%";
    if (STATE.mpDisplay === "CNT") return `${fmtQty(cnt)}`;
    if (STATE.mpDisplay === "PCT") return `${pct}`;
    return `${fmtQty(cnt)} (${pct})`;
  }

  async function saveManpowerEmpAction(empKey: string, field: "hr_status" | "supervisor_action", val: string) {
    const cur = MANPOWER_ACTIONS[empKey] || { hr_status: "", supervisor_action: "" };
    cur[field] = val;
    MANPOWER_ACTIONS[empKey] = cur;
    try {
      await fetch("/api/save_manpower_action", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          emp_key: empKey,
          hr_status: cur.hr_status,
          supervisor_action: cur.supervisor_action,
        }),
      });
    } catch { /* ignore */ }
  }

  function renderManpowerTab() {
    const mp = DATA?.manpower;
    const tbMf = document.getElementById("tb-mp-mf-summary");
    const tfMf = document.getElementById("tf-mp-mf-summary");
    const fourGrid = document.getElementById("mp-four-mf-shift-grid");
    const tbWl = document.getElementById("tb-mp-watchlist");
    if (!tbMf || !tfMf || !fourGrid || !tbWl) return;

    if (!mp || !mp.available || !mp.records || mp.records.length === 0) {
      tbMf.innerHTML = `<tr><td colspan="14" class="center" style="padding:20px;color:var(--text-muted)">
        No attendance files found in <strong>${escHtml(mp?.folder_path || "Input/Manpower Data")}</strong>. Place the 4 folders (MF1, MF2, MF3, Machining) with their files and refresh.
      </td></tr>`;
      tfMf.innerHTML = "";
      fourGrid.innerHTML = "";
      tbWl.innerHTML = "";
      return;
    }

    const yrF = (document.getElementById("sel-mp-year") as HTMLSelectElement | null)?.value || "ALL";
    const moF = (document.getElementById("sel-mp-month") as HTMLSelectElement | null)?.value || "ALL";
    const shiftF = (document.getElementById("sel-mp-shift") as HTMLSelectElement | null)?.value || "ALL";
    const catF = (document.getElementById("sel-mp-cat") as HTMLSelectElement | null)?.value || "ALL";
    const qSearch = ((document.getElementById("inp-mp-search") as HTMLInputElement | null)?.value || "").trim().toLowerCase();

    const scopedDates = (mp.dates || []).filter((d: any) => {
      if (yrF !== "ALL" && d.year !== yrF) return false;
      if (moF !== "ALL" && d.month !== moF) return false;
      if (STATE.selectedDate && d.date > STATE.selectedDate) return false;
      return true;
    });
    const validDateSet = new Set<string>(scopedDates.map((d: any) => d.date));
    const selDateInScope = validDateSet.has(STATE.selectedDate)
      ? STATE.selectedDate
      : (scopedDates.length ? scopedDates[scopedDates.length - 1].date : "");
    const dispSelDate = CAL_MAP[selDateInScope]?.display || selDateInScope || "--";

    let elapsedWorkD = 0;
    const calList = DATA.meta.calendar || [];
    calList.forEach((c: any) => {
      if (!validDateSet.has(c.date)) return;
      if (c.is_working) elapsedWorkD++;
    });
    if (elapsedWorkD <= 0) elapsedWorkD = scopedDates.length || 1;

    const moNumKey = moF && moF.includes("-") ? ("M_" + moF.split("-")[1]) : "";
    const moReqMap = (mp.requirements_by_month && (mp.requirements_by_month[moF] || mp.requirements_by_month[moNumKey])) || {};

    let totalMonthWorkD = 0;
    let remMonthWorkD = 0;
    calList.forEach((c: any) => {
      if (!c.date || !c.is_working) return;
      if (moF !== "ALL" && !c.date.startsWith(moF)) return;
      totalMonthWorkD++;
      if (selDateInScope && c.date > selDateInScope) remMonthWorkD++;
    });
    if (totalMonthWorkD <= 0) totalMonthWorkD = (mp.working_days_by_month && mp.working_days_by_month[moF]) || 27;

    const recs = mp.records.filter((r: any) => {
      if (!validDateSet.has(r.date)) return false;
      if (STATE.mf !== "ALL" && normalizeMFShortJS(r.unit) !== normalizeMFShortJS(STATE.mf) && r.unit !== STATE.mf) return false;
      if (shiftF !== "ALL" && r.shift !== shiftF) return false;
      if (catF !== "ALL" && r.category !== catF) return false;
      return true;
    });

    const allUnitsOrder = ["MF1", "MF2", "MF3", "Machining"];
    const activeUnits = allUnitsOrder.filter(u =>
      STATE.mf === "ALL" || normalizeMFShortJS(u) === normalizeMFShortJS(STATE.mf) || u === STATE.mf
    );

    const mfAgg: Record<string, any> = {};
    const unitShiftAgg: Record<string, Record<string, any>> = {};
    const dateMap: Record<string, any> = {};
    const dowMap: Record<string, any> = {};

    activeUnits.forEach(u => {
      const dailyReq = Number(moReqMap[u] || 0);
      mfAgg[u] = {
        unit: u,
        daily_req: dailyReq,
        d_roaster_plan: 0,
        d_pres: 0, d_abs: 0, d_leave: 0,
        c_crm_plan: dailyReq * elapsedWorkD,
        month_crm_plan: dailyReq * totalMonthWorkD,
        c_roaster_plan: 0,
        c_pres: 0, c_abs: 0, c_leave: 0,
      };
      unitShiftAgg[u] = {};
    });

    recs.forEach((r: any) => {
      if (r.status === "OFF") return;
      const u = r.unit;
      if (!mfAgg[u]) {
        const dailyReq = Number(moReqMap[u] || 0);
        mfAgg[u] = {
          unit: u, daily_req: dailyReq,
          d_roaster_plan: 0, d_pres: 0, d_abs: 0, d_leave: 0,
          c_crm_plan: dailyReq * elapsedWorkD,
          month_crm_plan: dailyReq * totalMonthWorkD,
          c_roaster_plan: 0, c_pres: 0, c_abs: 0, c_leave: 0,
        };
        unitShiftAgg[u] = {};
      }

      const isSelD = r.date === selDateInScope;
      const isP = r.status === "PRESENT";
      const isL = r.status === "LEAVE";
      const isA = r.status === "ABSENT";

      mfAgg[u].c_roaster_plan++;
      if (isP) mfAgg[u].c_pres++;
      if (isL) mfAgg[u].c_leave++;
      if (isA) mfAgg[u].c_abs++;

      if (isSelD) {
        mfAgg[u].d_roaster_plan++;
        if (isP) mfAgg[u].d_pres++;
        if (isL) mfAgg[u].d_leave++;
        if (isA) mfAgg[u].d_abs++;
      }

      const sh = r.shift || "General";
      if (!unitShiftAgg[u][sh]) {
        unitShiftAgg[u][sh] = { shift: sh, d_roaster: 0, d_pres: 0, d_abs: 0, d_leave: 0, c_roaster: 0, c_pres: 0, c_abs: 0, c_leave: 0 };
      }
      const sg = unitShiftAgg[u][sh];
      sg.c_roaster++;
      if (isP) sg.c_pres++;
      if (isL) sg.c_leave++;
      if (isA) sg.c_abs++;
      if (isSelD) {
        sg.d_roaster++;
        if (isP) sg.d_pres++;
        if (isL) sg.d_leave++;
        if (isA) sg.d_abs++;
      }

      if (!dateMap[r.date]) {
        dateMap[r.date] = { date: r.date, short: r.short, weekday: r.weekday, plan: 0, pres: 0, leave: 0, abs: 0 };
      }
      if (isP) dateMap[r.date].pres++;
      if (isL) dateMap[r.date].leave++;
      if (isA) dateMap[r.date].abs++;

      if (!dowMap[r.weekday]) {
        dowMap[r.weekday] = { weekday: r.weekday, plan: 0, pres: 0, leave: 0, abs: 0 };
      }
      if (isP) dowMap[r.weekday].pres++;
      if (isL) dowMap[r.weekday].leave++;
      if (isA) dowMap[r.weekday].abs++;
    });

    const totalDailyReq = Object.values(mfAgg).reduce((s: number, g: any) => s + g.daily_req, 0);
    Object.values(dateMap).forEach((d: any) => {
      const wFlag = CAL_MAP[d.date] ? Number(CAL_MAP[d.date].is_working || 0) : 1;
      d.plan = wFlag ? totalDailyReq : 0;
    });
    Object.values(dowMap).forEach((dw: any) => {
      dw.plan = totalDailyReq;
    });

    tbMf.innerHTML = "";
    let tDailyReq = 0, tDRP = 0, tDP = 0, tDA = 0, tDL = 0;
    let tCCP = 0, tCRP = 0, tCP = 0, tCA = 0, tCL = 0, tMonthCRM = 0;

    const mfList = Object.values(mfAgg);
    mfList.forEach((g: any) => {
      const cCrmRound = Math.round(g.c_crm_plan);
      const cDelta = g.c_pres - cCrmRound;
      const absPct = g.c_roaster_plan > 0 ? (g.c_abs / g.c_roaster_plan * 100) : 0;
      const lvPct = g.c_roaster_plan > 0 ? (g.c_leave / g.c_roaster_plan * 100) : 0;
      const combPct = g.c_roaster_plan > 0 ? ((g.c_abs + g.c_leave) / g.c_roaster_plan * 100) : 0;
      const pendingMonthHeadcount = Math.max(0, Math.round(g.month_crm_plan) - g.c_pres);
      const askRate = remMonthWorkD > 0 ? Math.ceil(pendingMonthHeadcount / remMonthWorkD) : pendingMonthHeadcount;

      const dCol = getPlanActualColor(g.d_pres, g.daily_req);
      const cCol = getPlanActualColor(g.c_pres, cCrmRound);
      const pillCls = combPct > 10 ? "red" : (combPct > 5 ? "amber" : "green");

      tDailyReq += g.daily_req;
      tDRP += g.d_roaster_plan; tDP += g.d_pres; tDA += g.d_abs; tDL += g.d_leave;
      tCCP += cCrmRound; tCRP += g.c_roaster_plan; tCP += g.c_pres; tCA += g.c_abs; tCL += g.c_leave;
      tMonthCRM += Math.round(g.month_crm_plan);

      tbMf.innerHTML += `
        <tr>
          <td style="font-weight:900">${escHtml(g.unit)}</td>
          <td class="num" style="color:var(--blue);font-weight:800">${fmtQty(Math.round(g.daily_req))}</td>
          <td class="num">${fmtQty(g.d_roaster_plan)}</td>
          <td class="num" style="color:${dCol};font-weight:800">${fmtQty(g.d_pres)}</td>
          <td class="num" style="color:var(--red);font-weight:700">${fmtQty(g.d_abs)}</td>
          <td class="num" style="color:var(--amber);font-weight:700">${fmtQty(g.d_leave)}</td>
          <td class="num" style="color:var(--blue);font-weight:800">${fmtQty(cCrmRound)}</td>
          <td class="num">${fmtQty(g.c_roaster_plan)}</td>
          <td class="num" style="color:${cCol};font-weight:800">${fmtQty(g.c_pres)}</td>
          <td class="num" style="color:${cCol};font-weight:900">${cDelta >= 0 ? "+" : ""}${fmtQty(cDelta)}</td>
          <td class="num" style="color:var(--red);font-weight:700">${absPct.toFixed(1)}%</td>
          <td class="num" style="color:var(--amber);font-weight:700">${lvPct.toFixed(1)}%</td>
          <td class="num"><span class="pill ${pillCls}">${combPct.toFixed(1)}%</span></td>
          <td class="num" style="color:var(--cyan);font-weight:900">${fmtQty(askRate)} /d</td>
        </tr>
      `;
    });

    const tCDelta = tCP - tCCP;
    const tAbsPct = tCRP > 0 ? (tCA / tCRP * 100) : 0;
    const tLvPct = tCRP > 0 ? (tCL / tCRP * 100) : 0;
    const tCombPct = tCRP > 0 ? ((tCA + tCL) / tCRP * 100) : 0;
    const tAttPct = tCCP > 0 ? (tCP / tCCP * 100) : 0;
    const tPendingMonth = Math.max(0, tMonthCRM - tCP);
    const tAskRate = remMonthWorkD > 0 ? Math.ceil(tPendingMonth / remMonthWorkD) : tPendingMonth;

    tfMf.innerHTML = `
      <tr>
        <td>TOTAL (${escHtml(STATE.mf === "ALL" ? "ALL MF" : STATE.mf)})</td>
        <td class="num">${fmtQty(Math.round(tDailyReq))}</td>
        <td class="num">${fmtQty(tDRP)}</td>
        <td class="num" style="color:${getPlanActualColor(tDP, tDailyReq)}">${fmtQty(tDP)}</td>
        <td class="num" style="color:var(--red)">${fmtQty(tDA)}</td>
        <td class="num" style="color:var(--amber)">${fmtQty(tDL)}</td>
        <td class="num">${fmtQty(tCCP)}</td>
        <td class="num">${fmtQty(tCRP)}</td>
        <td class="num" style="color:${getPlanActualColor(tCP, tCCP)}">${fmtQty(tCP)}</td>
        <td class="num" style="color:${getPlanActualColor(tCP, tCCP)}">${tCDelta >= 0 ? "+" : ""}${fmtQty(tCDelta)}</td>
        <td class="num" style="color:var(--red)">${tAbsPct.toFixed(1)}%</td>
        <td class="num" style="color:var(--amber)">${tLvPct.toFixed(1)}%</td>
        <td class="num">${tCombPct.toFixed(1)}%</td>
        <td class="num" style="color:var(--cyan)">${fmtQty(tAskRate)} /d</td>
      </tr>
    `;

    const setEl = (id: string, val: string) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    setEl("mp-kpi-day-lbl", dispSelDate);
    setEl("mp-kpi-day-pres", `${fmtQty(tDP)} / ${fmtQty(Math.round(tDailyReq))} Present`);
    setEl("mp-kpi-day-loss", `Abs: ${fmtQty(tDA)} • Leave: ${fmtQty(tDL)}`);
    setEl("mp-kpi-cumm-att-pill", `${tAttPct.toFixed(1)}% Att.`);
    setEl("mp-kpi-cumm-pres", `${fmtQty(tCP)} Present`);
    setEl("mp-kpi-cumm-plan", `${fmtQty(tCCP)} CRM Plan`);
    setEl("mp-kpi-leave-pct", `${tLvPct.toFixed(1)}%`);
    setEl("mp-kpi-leave", fmtMPMetric(tCL, tCRP));
    setEl("mp-kpi-abs-pct", `${tAbsPct.toFixed(1)}%`);
    setEl("mp-kpi-abs", fmtMPMetric(tCA, tCRP));
    setEl("mp-kpi-loss-pct", `${tCombPct.toFixed(1)}% Loss`);
    setEl("mp-kpi-cumm-delta", `${tCDelta >= 0 ? "+" : ""}${fmtQty(tCDelta)}`);

    const sortedRisks = [...mfList].sort((a: any, b: any) => {
      const la = a.c_roaster_plan > 0 ? ((a.c_leave + a.c_abs) / a.c_roaster_plan) : 0;
      const lb = b.c_roaster_plan > 0 ? ((b.c_leave + b.c_abs) / b.c_roaster_plan) : 0;
      return lb - la;
    });
    if (sortedRisks.length > 0) {
      const topR: any = sortedRisks[0];
      const topLp = topR.c_roaster_plan > 0 ? ((topR.c_leave + topR.c_abs) / topR.c_roaster_plan * 100).toFixed(1) : "0.0";
      setEl("mp-kpi-top-risk", topR.unit);
      setEl("mp-kpi-top-risk-sub", `${topLp}% Loss`);
    }

    let onRollPres = 0, onRollTotal = 0, contractPres = 0, contractTotal = 0;
    (mp.employees || []).forEach((e: any) => {
      const catUp = String(e.category || "").toUpperCase();
      const isContract = catUp.includes("CONTRACT") || catUp.includes("NAPS") || catUp.includes("TRAINEE");
      if (isContract) {
        contractTotal += (e.present_days + e.leave_days + e.absent_days);
        contractPres += e.present_days;
      } else {
        onRollTotal += (e.present_days + e.leave_days + e.absent_days);
        onRollPres += e.present_days;
      }
    });
    const onRollRate = onRollTotal > 0 ? (onRollPres / onRollTotal * 100) : 0;
    const contractRate = contractTotal > 0 ? (contractPres / contractTotal * 100) : 0;

    const estLossRupees = tCA * 1500;
    const estLossLakhs = (estLossRupees / 1e5).toFixed(2);

    const impEl = document.getElementById("mp-insight-production-impact");
    if (impEl) {
      impEl.innerHTML = `
        <strong>Production Deficit Impact:</strong> Unplanned absenteeism of <strong>${fmtQty(tCA)} mandays</strong> across ${elapsedWorkD} working days has driven cumulative actual headcount to <strong>${fmtQty(tCP)}</strong> vs CRM plan of <strong>${fmtQty(tCCP)}</strong> (Delta: <span style="color:${tCDelta >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${tCDelta >= 0 ? "+" : ""}${fmtQty(tCDelta)}</span>).<br/>
        <strong>Asking Rate Action:</strong> To recover lost month targets, each MiniFactory is currently asked to run at an average asking rate of <strong>${fmtQty(tAskRate)} units/day</strong> for the remaining ${remMonthWorkD} working days.
      `;
    }

    const costEl = document.getElementById("mp-insight-cost-estimator");
    if (costEl) {
      costEl.innerHTML = `
        <strong>Financial Burden (₹1,500/day burden rate):</strong> Total unplanned absence count of <strong>${fmtQty(tCA)} mandays</strong> equates to an estimated labor value loss of <strong>₹${estLossLakhs} Lakhs</strong>.<br/>
        <strong>Throughput Impact:</strong> Reduced operator availability at bottleneck machines (especially in Machining and MF2) directly creates queue time delays and risks missing weekly customer dispatch commitments.
      `;
    }

    const catEl = document.getElementById("mp-insight-category-breakdown");
    if (catEl) {
      catEl.innerHTML = `
        <strong>On-Roll Reliability:</strong> Attendance rate is <strong>${onRollRate.toFixed(1)}%</strong> (${fmtQty(onRollPres)} present out of ${fmtQty(onRollTotal)} scheduled man-days).<br/>
        <strong>Contract / NAPS Reliability:</strong> Attendance rate is <strong>${contractRate.toFixed(1)}%</strong> (${fmtQty(contractPres)} present out of ${fmtQty(contractTotal)} scheduled man-days).<br/>
        <em>Recommendation:</em> Focus HR retention & casual leave counselling on contract/NAPS cohorts exhibiting higher turnover.
      `;
    }

    const badgeEl = document.getElementById("mp-cost-est-badge");
    if (badgeEl) badgeEl.textContent = `Est. Absenteeism Loss: ₹${estLossLakhs} L`;

    fourGrid.innerHTML = "";
    const mfColors: Record<string, string> = { MF1: "#1d4ed8", MF2: "#059669", MF3: "#7c3aed", Machining: "#d97706" };
    activeUnits.forEach(u => {
      const shDict = unitShiftAgg[u] || {};
      const shRows = Object.values(shDict).sort((a: any, b: any) => a.shift.localeCompare(b.shift));
      const bCol = mfColors[u] || "#17365d";

      let rowsHtml = "";
      shRows.forEach((sr: any) => {
        const sDelta = sr.c_pres - sr.c_roaster;
        const sLoss = sr.c_leave + sr.c_abs;
        const sLossPct = sr.c_roaster > 0 ? (sLoss / sr.c_roaster * 100) : 0;
        const sCol = getPlanActualColor(sr.c_pres, sr.c_roaster);
        const sPill = getPlanActualBadgeClass(sr.c_pres, sr.c_roaster);
        rowsHtml += `
          <tr>
            <td style="font-weight:800">${escHtml(sr.shift)}</td>
            <td class="num">${fmtQty(sr.d_roaster)}</td>
            <td class="num" style="color:${getPlanActualColor(sr.d_pres, sr.d_roaster)};font-weight:800">${fmtQty(sr.d_pres)}</td>
            <td class="num" style="color:var(--red)">${fmtQty(sr.d_abs)}</td>
            <td class="num" style="color:var(--amber)">${fmtQty(sr.d_leave)}</td>
            <td class="num" style="font-weight:700">${fmtQty(sr.c_roaster)}</td>
            <td class="num" style="color:${sCol};font-weight:800">${fmtQty(sr.c_pres)}</td>
            <td class="num" style="color:${sCol};font-weight:800">${sDelta >= 0 ? "+" : ""}${fmtQty(sDelta)}</td>
            <td class="num" style="color:var(--amber)">${fmtQty(sr.c_leave)}</td>
            <td class="num" style="color:var(--red)">${fmtQty(sr.c_abs)}</td>
            <td class="num"><span class="pill ${sPill}">${sLossPct.toFixed(1)}%</span></td>
          </tr>
        `;
      });

      fourGrid.innerHTML += `
        <div class="deu-card">
          <div class="deu-card-hdr">
            <div style="display:flex;align-items:center;gap:6px;">
              <span class="deu-num-badge" style="background:${bCol};">${escHtml(u.slice(0, 3))}</span>
              <span>${escHtml(u)} — Shift-Wise Manpower</span>
            </div>
            <span class="pill blue">Daily Req: ${fmtQty(Math.round(mfAgg[u]?.daily_req || 0))}</span>
          </div>
          <div class="deu-mf-tbl-area" style="max-height:210px;border-top:none;">
            <table class="data-grid">
              <thead>
                <tr>
                  <th>Shift</th>
                  <th class="num">Dt Plan</th>
                  <th class="num">Dt Pres</th>
                  <th class="num">Dt Abs</th>
                  <th class="num">Dt Lv</th>
                  <th class="num">Cumm Plan</th>
                  <th class="num">Cumm Pres</th>
                  <th class="num">Delta</th>
                  <th class="num">Leave</th>
                  <th class="num">Absent</th>
                  <th class="num">Loss %</th>
                </tr>
              </thead>
              <tbody>${rowsHtml || `<tr><td colspan="11" class="center" style="padding:12px;color:var(--text-muted)">No shift records for ${escHtml(u)}.</td></tr>`}</tbody>
            </table>
          </div>
        </div>
      `;
    });

    const trendList = Object.values(dateMap).sort((a: any, b: any) => a.date.localeCompare(b.date));
    const trBox = document.getElementById("chart-mp-trend");
    if (trBox && STATE.mpGraphVisible && trBox.clientWidth > 60) {
      if (!trendList.length) {
        trBox.innerHTML = `<div style="padding:18px;color:var(--text-muted)">No manpower trend data for selected filters.</div>`;
      } else {
        let runPlan = 0, runAct = 0;
        const cumSeries = trendList.map((d: any) => {
          runPlan += d.plan;
          runAct += d.pres;
          return { short: d.short, cumPlan: runPlan, cumAct: runAct, delta: runAct - runPlan };
        });

        const w = trBox.clientWidth - 8;
        const h = trBox.clientHeight - 8;
        const padL = 52, padR = 16, padT = 24, padB = 32;
        const plotW = Math.max(80, w - padL - padR);
        const plotH = Math.max(50, h - padT - padB);

        const maxY = Math.max(10, ...cumSeries.map(x => Math.max(x.cumPlan, x.cumAct))) * 1.15;
        const minY = Math.min(0, ...cumSeries.map(x => x.delta)) * 1.15;
        const nice = computeNiceAxis(maxY - minY, 4);
        const yTopVal = minY < 0 ? nice.axisMax + minY : nice.axisMax;
        const yBotVal = minY < 0 ? minY : 0;
        const spanY = Math.max(1, yTopVal - yBotVal);

        const toY = (v: number) => padT + plotH - ((v - yBotVal) / spanY) * plotH;
        const stepX = plotW / cumSeries.length;

        let svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" shape-rendering="geometricPrecision">`;
        svg += `
          <line x1="${padL}" y1="9" x2="${padL + 18}" y2="9" stroke="#17365d" stroke-width="2.5"/><text x="${padL + 22}" y="13" fill="var(--text-main)" font-size="10" font-weight="700">Cumm. Plan</text>
          <line x1="${padL + 98}" y1="9" x2="${padL + 116}" y2="9" stroke="#059669" stroke-width="2.5"/><text x="${padL + 120}" y="13" fill="var(--text-main)" font-size="10" font-weight="700">Cumm. Actual</text>
          <line x1="${padL + 205}" y1="9" x2="${padL + 223}" y2="9" stroke="#ea580c" stroke-width="2.2" stroke-dasharray="4,2"/><text x="${padL + 227}" y="13" fill="var(--text-main)" font-size="10" font-weight="700">Delta (Act - Plan)</text>
        `;

        for (let i = 0; i <= 4; i++) {
          const tv = yBotVal + (spanY * i / 4);
          const yy = toY(tv);
          svg += `<line x1="${padL}" y1="${yy}" x2="${w - padR}" y2="${yy}" stroke="var(--border)" stroke-dasharray="2,2"/>`;
          svg += `<text x="${padL - 5}" y="${yy + 3}" text-anchor="end" fill="var(--text-main)" font-size="9.5" font-weight="700">${fmtAxisTick(tv)}</text>`;
        }

        const ptsPlan = cumSeries.map((x, i) => `${padL + i * stepX + stepX / 2},${toY(x.cumPlan)}`).join(" ");
        const ptsAct = cumSeries.map((x, i) => `${padL + i * stepX + stepX / 2},${toY(x.cumAct)}`).join(" ");
        const ptsDel = cumSeries.map((x, i) => `${padL + i * stepX + stepX / 2},${toY(x.delta)}`).join(" ");

        svg += `<polyline fill="none" stroke="#17365d" stroke-width="2.5" points="${ptsPlan}"/>`;
        svg += `<polyline fill="none" stroke="#059669" stroke-width="2.5" points="${ptsAct}"/>`;
        svg += `<polyline fill="none" stroke="#ea580c" stroke-width="2" stroke-dasharray="4,2" points="${ptsDel}"/>`;

        cumSeries.forEach((x, i) => {
          const cx = padL + i * stepX + stepX / 2;
          const yp = toY(x.cumPlan);
          const ya = toY(x.cumAct);
          const yd = toY(x.delta);
          svg += `<circle cx="${cx}" cy="${yp}" r="3" fill="#17365d"><title>${x.short} Cumm Plan: ${fmtQty(Math.round(x.cumPlan))}</title></circle>`;
          svg += `<circle cx="${cx}" cy="${ya}" r="3" fill="#059669"><title>${x.short} Cumm Actual: ${x.cumAct}</title></circle>`;
          svg += `<circle cx="${cx}" cy="${yd}" r="2.8" fill="#ea580c"><title>${x.short} Delta: ${x.delta >= 0 ? "+" : ""}${fmtQty(Math.round(x.delta))}</title></circle>`;
          svg += `<text x="${cx}" y="${padT + plotH + 14}" text-anchor="middle" fill="var(--text-main)" font-size="9.5" font-weight="700">${x.short}</text>`;
        });

        svg += `</svg>`;
        trBox.innerHTML = svg;
      }
    }

    const patBox = document.getElementById("chart-mp-pattern");
    if (patBox && STATE.mpGraphVisible) {
      const shiftAgg: Record<string, any> = {};
      activeUnits.forEach(u => {
        Object.values(unitShiftAgg[u] || {}).forEach((sr: any) => {
          if (!shiftAgg[sr.shift]) shiftAgg[sr.shift] = { shift: sr.shift, plan: 0, pres: 0, leave: 0, abs: 0 };
          shiftAgg[sr.shift].plan += sr.c_roaster;
          shiftAgg[sr.shift].pres += sr.c_pres;
          shiftAgg[sr.shift].leave += sr.c_leave;
          shiftAgg[sr.shift].abs += sr.c_abs;
        });
      });
      const shList = Object.values(shiftAgg).sort((a: any, b: any) => (b.leave + b.abs) / Math.max(1, b.plan) - (a.leave + a.abs) / Math.max(1, a.plan));
      const dowList = Object.values(dowMap).map((d: any) => ({
        ...d,
        lossPct: d.plan > 0 ? ((d.leave + d.abs) / d.plan * 100) : 0,
      })).sort((a: any, b: any) => b.lossPct - a.lossPct);

      let patHtml = `<div style="font-weight:800;font-size:10.5px;margin-bottom:6px;color:var(--blue);">Shift-Wise Plan vs Present &amp; Loss %</div>`;
      shList.forEach((s: any) => {
        const lp = s.plan > 0 ? ((s.leave + s.abs) / s.plan * 100) : 0;
        patHtml += `
          <div style="margin-bottom:7px;">
            <div style="display:flex;justify-content:space-between;font-size:10px;font-weight:700;">
              <span>${escHtml(s.shift)} (${s.pres}/${s.plan} Present)</span>
              <span style="color:${lp > 10 ? 'var(--red)' : 'var(--text-main)'}">Loss: ${lp.toFixed(1)}% (Abs: ${s.abs}, Lv: ${s.leave})</span>
            </div>
            <div style="height:8px;background:var(--bg-input);border:1px solid var(--border);border-radius:4px;overflow:hidden;margin-top:2px;">
              <div style="width:${Math.min(100, lp * 3)}%;height:100%;background:${lp > 10 ? '#dc2626' : '#f59e0b'};"></div>
            </div>
          </div>
        `;
      });

      patHtml += `<div style="font-weight:800;font-size:10.5px;margin:10px 0 5px 0;color:var(--purple);">Day-of-Week Loss Pattern</div><div style="display:flex;gap:6px;flex-wrap:wrap;">`;
      dowList.forEach((d: any) => {
        patHtml += `<span class="pill ${d.lossPct > 10 ? 'red' : 'blue'}" style="padding:3px 8px;font-size:9.5px;">${escHtml(d.weekday)}: ${d.lossPct.toFixed(1)}% Loss (${d.abs} Abs)</span>`;
      });
      patHtml += `</div>`;
      patBox.innerHTML = patHtml;
    }

    const allEmps = (mp.employees || []).filter((e: any) => {
      if (STATE.mf !== "ALL" && normalizeMFShortJS(e.unit) !== normalizeMFShortJS(STATE.mf) && e.unit !== STATE.mf) return false;
      if (shiftF !== "ALL" && e.primary_shift !== shiftF) return false;
      if (catF !== "ALL" && e.category !== catF) return false;
      if (STATE.mpWatchlist === "CHRONIC" && !e.is_chronic) return false;
      if (qSearch && !`${e.unit} ${e.emp_no} ${e.name} ${e.category} ${e.primary_shift}`.toLowerCase().includes(qSearch)) return false;
      return true;
    });

    const chronicTotalCount = (mp.employees || []).filter((e: any) => e.is_chronic && (STATE.mf === "ALL" || normalizeMFShortJS(e.unit) === normalizeMFShortJS(STATE.mf) || e.unit === STATE.mf)).length;
    setEl("mp-kpi-chronic-cnt", `${chronicTotalCount} Flagged`);

    tbWl.innerHTML = "";
    if (allEmps.length === 0) {
      tbWl.innerHTML = `<tr><td colspan="12" class="center" style="padding:18px;color:var(--text-muted)">
        ${STATE.mpWatchlist === "CHRONIC" ? "No employees with >= 3 consecutive or >= 3 total unplanned absences." : "No employees match the selected filters."}
      </td></tr>`;
    } else {
      allEmps.forEach((e: any) => {
        const empKey = `${e.unit}::${e.emp_no}`;
        const savedAct = MANPOWER_ACTIONS[empKey] || { hr_status: "", supervisor_action: "" };
        const flagBadge = e.is_chronic ? `<span class="pill red" style="margin-left:4px;">CHRONIC</span>` : "";
        tbWl.innerHTML += `
          <tr ${e.is_chronic ? 'style="background:rgba(239,68,68,0.08);"' : ""}>
            <td style="font-weight:800">${escHtml(e.unit)}</td>
            <td style="font-weight:800;color:var(--blue)">${escHtml(e.emp_no)}</td>
            <td style="font-weight:700">${escHtml(e.name)} ${flagBadge}</td>
            <td>${escHtml(e.category)}</td>
            <td>${escHtml(e.primary_shift)}</td>
            <td class="num" style="color:var(--green);font-weight:800">${e.present_days}</td>
            <td class="num" style="color:var(--amber);font-weight:700">${e.leave_days}</td>
            <td class="num" style="color:var(--red);font-weight:800">${e.absent_days}</td>
            <td class="num" style="font-weight:900;color:${e.max_consec_absent >= 3 ? 'var(--red)' : 'var(--text-main)'}">${e.max_consec_absent} d</td>
            <td class="wrap-cell" style="font-size:10px;">${escHtml(e.absent_dates)}</td>
            <td><input type="text" class="search-inp" style="width:140px;" value="${escHtml(savedAct.hr_status)}" placeholder="Enter HR Call / Reason..." onchange="saveManpowerEmpAction('${escHtml(empKey)}','hr_status',this.value)" /></td>
            <td><input type="text" class="search-inp" style="width:140px;" value="${escHtml(savedAct.supervisor_action)}" placeholder="Supervisor Action..." onchange="saveManpowerEmpAction('${escHtml(empKey)}','supervisor_action',this.value)" /></td>
          </tr>
        `;
      });
    }
  }

  function renderCRMTab() {
    const crm = DATA?.crm;
    const th = document.getElementById("th-crm-rollover");
    const tb = document.getElementById("tb-crm-rollover");
    const tf = document.getElementById("tf-crm-rollover");
    if (!th || !tb || !tf) return;

    if (!crm || !crm.available || !crm.rows || crm.rows.length === 0) {
      th.innerHTML = "";
      tb.innerHTML = `<tr><td colspan="12" class="center" style="padding:20px;color:var(--text-muted)">CRM.xlsx not found in Input folder or no CB rows detected.</td></tr>`;
      tf.innerHTML = "";
      return;
    }

    const weeks = crm.weeks || [];
    const lineF = (document.getElementById("sel-crm-line") as HTMLSelectElement | null)?.value || "ALL";
    const q = ((document.getElementById("inp-crm-search") as HTMLInputElement | null)?.value || "").trim().toLowerCase();

    const rows = crm.rows.filter((r: any) => {
      if (!matchesMFAndLine(r.mf, r.line)) return false;
      if (lineF !== "ALL" && r.line !== lineF) return false;
      if (q && !`${r.line} ${r.part} ${r.desc} ${r.mf}`.toLowerCase().includes(q)) return false;
      return true;
    });

    let hdrHtml = `<tr>
      <th>Line</th>
      <th>Mini Factory</th>
      <th>Part no.</th>
      <th>Description</th>`;
    weeks.forEach((w: any) => {
      const wNo = w.week_no;
      if (wNo === 1) {
        hdrHtml += `<th class="num" title="${w.range}">WK01 Plan (CB)</th><th class="num">WK01 Act</th><th class="num">WK01 Delta</th>`;
      } else {
        hdrHtml += `<th class="num" title="${w.range}">WK0${wNo} Base</th><th class="num">WK0${wNo} Carry</th><th class="num" style="color:var(--blue)">WK0${wNo} Adj Plan</th><th class="num">WK0${wNo} Act</th><th class="num">WK0${wNo} Delta</th>`;
      }
    });
    hdrHtml += `<th class="num">Total Base</th><th class="num" style="color:var(--blue)">Total Adj Plan</th><th class="num">Actual TD</th><th class="num">Adj Plan Val</th></tr>`;
    th.innerHTML = hdrHtml;

    tb.innerHTML = "";
    let tBase = 0, tAdj = 0, tAct = 0, tVal = 0;

    rows.forEach((r: any) => {
      tBase += r.tot_base;
      tAdj += r.tot_adj;
      tAct += r.tot_act;
      tVal += r.tot_adj_val;

      let trHtml = `<tr>
        <td style="font-weight:700">${escHtml(r.line)}</td>
        <td>${escHtml(r.mf)}</td>
        <td style="font-weight:800;color:var(--blue)">${escHtml(r.part)}</td>
        <td>${escHtml(r.desc)}</td>`;

      weeks.forEach((w: any) => {
        const wNo = w.week_no;
        const wd = (r.weeks && r.weeks[String(wNo)]) || { base: 0, carryover: 0, adj: 0, act: null, delta: null };
        const actStr = wd.act !== null ? fmtQty(wd.act) : "--";
        const dStr = wd.delta !== null ? ((wd.delta > 0 ? "+" : "") + fmtQty(wd.delta)) : "--";
        const dColor = wd.delta === null ? "var(--text-muted)" : (wd.delta > 0 ? "var(--red)" : "var(--green)");

        if (wNo === 1) {
          trHtml += `
            <td class="num" style="font-weight:700">${fmtQty(wd.adj)}</td>
            <td class="num" style="color:var(--green);font-weight:700">${actStr}</td>
            <td class="num" style="color:${dColor};font-weight:800">${dStr}</td>`;
        } else {
          const cColor = wd.carryover > 0 ? "var(--amber)" : (wd.carryover < 0 ? "var(--green)" : "var(--text-muted)");
          trHtml += `
            <td class="num">${fmtQty(wd.base)}</td>
            <td class="num" style="color:${cColor};font-weight:700">${wd.carryover > 0 ? "+" : ""}${fmtQty(wd.carryover)}</td>
            <td class="num" style="font-weight:800;color:var(--blue)">${fmtQty(wd.adj)}</td>
            <td class="num" style="color:var(--green);font-weight:700">${actStr}</td>
            <td class="num" style="color:${dColor};font-weight:800">${dStr}</td>`;
        }
      });

      trHtml += `
        <td class="num">${fmtQty(r.tot_base)}</td>
        <td class="num" style="font-weight:900;color:var(--blue)">${fmtQty(r.tot_adj)}</td>
        <td class="num" style="font-weight:800;color:var(--green)">${fmtQty(r.tot_act)}</td>
        <td class="num" style="font-weight:800">${fmtVal(r.tot_adj_val)}</td>
      </tr>`;
      tb.innerHTML += trHtml;
    });

    const extraCols = weeks.reduce((acc: number, w: any) => acc + (w.week_no === 1 ? 3 : 5), 0);
    tf.innerHTML = `
      <tr>
        <td colspan="4">TOTAL (${rows.length} Parts)</td>
        <td colspan="${extraCols}"></td>
        <td class="num">${fmtQty(tBase)}</td>
        <td class="num" style="color:var(--blue)">${fmtQty(tAdj)}</td>
        <td class="num" style="color:var(--green)">${fmtQty(tAct)}</td>
        <td class="num">${fmtVal(tVal)}</td>
      </tr>
    `;
  }

  function renderKPIs(snap: any, rows: any[]) {
    let dayPlanQ = 0, dayPlanV = 0, dayActQ = 0, dayActV = 0;
    let cummPlanQ = 0, cummPlanV = 0, cummActQ = 0, cummActV = 0;
    let prorataQ = 0, monthPlanQ = 0;
    let curRateQ = 0, curRateV = 0, askRateQ = 0, askRateV = 0;

    rows.forEach(r => {
      dayPlanQ += r.day_plan_q;
      dayPlanV += r.day_plan_v;
      dayActQ += r.day_act_q;
      dayActV += r.day_act_v;
      cummPlanQ += r.cumm_plan_q;
      cummPlanV += r.cumm_plan_v;
      cummActQ += r.cumm_act_q;
      cummActV += r.cumm_act_v;
      prorataQ += r.prorata_q;
      monthPlanQ += r.tot_month_plan_q;
      curRateQ += r.cur_rate_q;
      curRateV += r.cur_rate_v;
      askRateQ += r.ask_rate_q;
      askRateV += r.ask_rate_v;
    });

    const dayAch = dayPlanQ > 0 ? (dayActQ / dayPlanQ * 100) : (dayActQ > 0 ? 100 : 0);
    const refCummQ = STATE.planMode === "PRORATA" ? prorataQ : cummPlanQ;
    const cummAch = refCummQ > 0 ? (cummActQ / refCummQ * 100) : (cummActQ > 0 ? 100 : 0);

    const setEl = (id: string, val: string) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    setEl("kpi-sel-date-pill", snap.displayDate);
    setEl("kpi-day-plan-qty", fmtQty(dayPlanQ) + " Nos");
    setEl("kpi-day-plan-val", fmtVal(dayPlanV));

    setEl("kpi-day-ach-pill", dayAch.toFixed(1) + "% Date Ach");
    setEl("kpi-day-act-qty", fmtQty(dayActQ) + " Nos");
    setEl("kpi-day-act-val", fmtVal(dayActV));

    setEl("kpi-cumm-plan-qty", fmtQty(cummPlanQ) + " Nos");
    setEl("kpi-cumm-plan-val", fmtVal(cummPlanV));

    setEl("kpi-cumm-ach-pill", cummAch.toFixed(1) + "% Cumm Ach");
    setEl("kpi-cumm-act-qty", fmtQty(cummActQ) + " Nos");
    setEl("kpi-cumm-act-val", fmtVal(cummActV));

    setEl("kpi-prorata-pill", snap.prorataPct + "% Elapsed");
    setEl("kpi-prorata-qty", fmtQty(prorataQ) + " Nos");
    setEl("kpi-month-plan-qty", fmtQty(monthPlanQ) + " Nos");

    setEl("kpi-rates-qty", `${fmtQty(curRateQ)} / ${fmtQty(askRateQ)} Nos/d`);
    setEl("kpi-rates-val", `${fmtVal(curRateV)} / ${fmtVal(askRateV)} /d`);
  }
  function drawProductionComboChart(snapOpt?: any, partsOpt?: any[]) {
    const box = document.getElementById("chart-prod-combo");
    if (!box || box.clientWidth < 80 || !DATA) return;

    const snap = snapOpt || computeMetricsForSelectedDate();
    const isVal = STATE.graphUnit === "VAL";
    const parts = (partsOpt || snap.parts.filter((r: any) => matchesMFAndLine(r.mf, r.line)))
      .filter((r: any) => !isVal || !r.is_machining);

    const seriesMode = STATE.graphSeries;
    const showCumm = seriesMode === "BOTH" || seriesMode === "CUMM";
    const showDaily = seriesMode === "BOTH" || seriesMode === "DAILY";
    const planCurveMode = (document.getElementById("sel-graph-plan") as HTMLSelectElement | null)?.value || "DEMAND_PRORATA";

    const validPartSet = new Set<string>(parts.map((p: any) => p.part));
    const machPartSet = new Set<string>(parts.filter((p: any) => p.is_machining).map((p: any) => p.part));
    const priceLookup: Record<string, number> = {};
    parts.forEach((p: any) => { priceLookup[p.part] = p.unit_price; });

    const totalMonthDemand = parts.reduce((acc: number, r: any) => acc + (isVal ? r.tot_month_plan_v : r.tot_month_plan_q), 0);
    const totWorkDays = Math.max(1, snap.totWorkDays);
    const straightDailyPlan = totalMonthDemand / totWorkDays;

    const daySchedPlanMap: Record<string, number> = {};
    const dayActMap: Record<string, number> = {};
    (DATA.daily_events || []).forEach((ev: any) => {
      if (!validPartSet.has(ev.part)) return;
      const mult = isVal ? (priceLookup[ev.part] || 0) : 1;
      const rawP = STATE.targetSrc === "CRM" ? (ev.crm_plan_q || 0) : (STATE.targetSrc === "SHEET" ? (ev.sheet_plan_q || 0) : (ev.plan_q || 0));
      if (!machPartSet.has(ev.part)) {
        daySchedPlanMap[ev.date] = (daySchedPlanMap[ev.date] || 0) + rawP * mult;
      }
      dayActMap[ev.date] = (dayActMap[ev.date] || 0) + ev.act_q * mult;
    });

    const machMonthTotal = parts
      .filter((p: any) => p.is_machining)
      .reduce((acc: number, r: any) => acc + (isVal ? r.tot_month_plan_v : r.tot_month_plan_q), 0);
    const machDailyAvg = machMonthTotal / totWorkDays;

    const cal = DATA.meta.calendar || [];
    if (!cal.length) {
      box.innerHTML = `<div style="padding:20px;color:var(--text-muted)">No calendar data available.</div>`;
      return;
    }

    let cumPlan = 0;
    let cumAct = 0;

    const days = cal.map((c: any) => {
      const isElapsed = !snap.selDate || c.date <= snap.selDate;
      const dPlanForCum = planCurveMode === "PROD_PLAN"
        ? ((daySchedPlanMap[c.date] || 0) + (c.is_working ? machDailyAvg : 0))
        : (c.is_working ? straightDailyPlan : 0);
      const dAct = isElapsed ? (dayActMap[c.date] || 0) : 0;

      cumPlan += dPlanForCum;
      if (isElapsed) cumAct += dAct;

      return {
        date: c.date,
        short_date: c.short_date,
        display_date: c.display,
        is_elapsed: isElapsed,
        day_act: dAct,
        cum_plan: cumPlan,
        cum_act: isElapsed ? cumAct : null,
      };
    });

    const targetAsOfSel = days.find((d: any) => d.date === snap.selDate)?.cum_plan || cumPlan;
    const actualAsOfSel = cumAct;

    const w = box.clientWidth - 12;
    const h = box.clientHeight - 12;
    const padL = 62, padR = 58, padT = 38, padB = 56;
    const plotW = Math.max(120, w - padL - padR);
    const plotH = Math.max(80, h - padT - padB);

    const divUnit = !isVal ? 1 : (STATE.scale === "M" ? 1e6 : (STATE.scale === "CR" ? 1e7 : (STATE.scale === "L" ? 1e5 : 1)));

    const rawMaxCumDisp = Math.max(1, ...days.map((d: any) => Math.max(d.cum_plan, d.cum_act || 0) / divUnit)) * 1.1;
    const rawMaxDailyDisp = Math.max(1, (straightDailyPlan / divUnit) * 1.35, ...days.map((d: any) => (d.day_act / divUnit) * 1.2));

    const niceCum = computeNiceAxis(rawMaxCumDisp, 5);
    const niceDaily = computeNiceAxis(rawMaxDailyDisp, 5);

    const leftAxisDispMax = showCumm ? niceCum.axisMax : niceDaily.axisMax;
    const rightAxisDispMax = showDaily ? niceDaily.axisMax : niceCum.axisMax;

    const leftAxisRawMax = leftAxisDispMax * divUnit;
    const rightAxisRawMax = rightAxisDispMax * divUnit;

    const fmtLabel = (v: number) => isVal ? fmtValShort(v) : fmtQty(v);
    const stepX = plotW / days.length;
    const barW = Math.min(20, Math.max(6, stepX * 0.56));

    let svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">`;

    for (let i = 0; i <= 5; i++) {
      const y = padT + plotH - (plotH * i / 5);
      const vL = leftAxisDispMax * i / 5;
      const vR = rightAxisDispMax * i / 5;
      svg += `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="var(--border)" stroke-dasharray="2,2"/>`;
      svg += `<text x="${padL - 6}" y="${y + 3}" text-anchor="end" fill="var(--text-muted)" font-size="9.5" font-weight="600">${fmtAxisTick(vL)}</text>`;
      if (showDaily) {
        svg += `<text x="${w - padR + 6}" y="${y + 3}" text-anchor="start" fill="var(--text-muted)" font-size="9.5" font-weight="600">${fmtAxisTick(vR)}</text>`;
      }
    }

    const miniX = padL + 12;
    const miniY = padT + 4;
    const miniMax = Math.max(1, targetAsOfSel, actualAsOfSel);
    const miniBarMaxW = 145;
    const wPlanMini = (targetAsOfSel / miniMax) * miniBarMaxW;
    const wActMini = (actualAsOfSel / miniMax) * miniBarMaxW;

    svg += `
      <rect x="${miniX}" y="${miniY}" width="198" height="54" fill="var(--bg-panel)" stroke="var(--border)" rx="3"/>
      <rect x="${miniX + 8}" y="${miniY + 10}" width="${Math.max(4, wPlanMini)}" height="12" fill="#17365d" rx="1"/>
      <text x="${miniX + 12 + Math.max(4, wPlanMini) / 2}" y="${miniY + 19}" text-anchor="middle" fill="#fff" font-size="9" font-weight="800">${fmtLabel(targetAsOfSel)}</text>
      <rect x="${miniX + 8}" y="${miniY + 25}" width="${Math.max(4, wActMini)}" height="12" fill="#2563eb" rx="1"/>
      <text x="${miniX + 12 + Math.max(4, wActMini) / 2}" y="${miniY + 34}" text-anchor="middle" fill="#fff" font-size="9" font-weight="800">${fmtLabel(actualAsOfSel)}</text>
      <text x="${miniX + 8}" y="${miniY + 48}" fill="var(--text-muted)" font-size="8.5" font-weight="700">Navy: Cumm Plan | Blue: Cumm Actual</text>
    `;

    const callW = 230;
    const callX = padL + (plotW / 2) - (callW / 2);
    const callValStr = isVal ? `${fmtValShort(straightDailyPlan)} ${scaleUnitLabel()}/day` : `${fmtQty(straightDailyPlan)} Nos/day`;
    svg += `
      <rect x="${callX}" y="4" width="${callW}" height="28" fill="var(--bg-card)" stroke="#ea580c" stroke-width="1.2" rx="3"/>
      <text x="${callX + callW / 2}" y="16" text-anchor="middle" fill="#dc2626" font-size="10" font-weight="800">Daily Plan (Straight Line)</text>
      <text x="${callX + callW / 2}" y="28" text-anchor="middle" fill="#dc2626" font-size="10.5" font-weight="900">${callValStr}</text>
    `;

    if (showDaily) {
      const dailyAxisRawMax = showCumm ? rightAxisRawMax : leftAxisRawMax;
      days.forEach((d: any, idx: number) => {
        const cx = padL + idx * stepX + stepX / 2;
        if (d.is_elapsed && d.day_act > 0) {
          const hA = Math.min(plotH, (d.day_act / dailyAxisRawMax) * plotH);
          const yA = padT + plotH - hA;
          svg += `<rect x="${cx - barW / 2}" y="${yA}" width="${barW}" height="${hA}" fill="#bae6fd" stroke="#38bdf8" stroke-width="1.1" rx="2" style="cursor:pointer" onclick="selectDateFromChart('${d.date}')">
            <title>${d.display_date} | Daily Actual: ${isVal ? fmtVal(d.day_act) : fmtQty(d.day_act)}</title>
          </rect>`;
          svg += `<text x="${cx}" y="${Math.max(padT + 10, yA - 3)}" text-anchor="middle" fill="#0369a1" font-size="8.5" font-weight="800">${fmtLabel(d.day_act)}</text>`;
        }
      });

      const yStraight = padT + plotH - Math.min(plotH, (straightDailyPlan / dailyAxisRawMax) * plotH);
      svg += `<line x1="${padL}" y1="${yStraight}" x2="${w - padR}" y2="${yStraight}" stroke="#ea580c" stroke-width="2.4"/>`;
      days.forEach((d: any, idx: number) => {
        const cx = padL + idx * stepX + stepX / 2;
        svg += `<circle cx="${cx}" cy="${yStraight}" r="2.6" fill="#ea580c">
          <title>${d.display_date} | Daily Plan: ${isVal ? fmtVal(straightDailyPlan) : fmtQty(straightDailyPlan)}</title>
        </circle>`;
      });
    }

    days.forEach((d: any, idx: number) => {
      const cx = padL + idx * stepX + stepX / 2;
      const isSel = d.date === snap.selDate;
      svg += `<text x="${cx}" y="${padT + plotH + 12}" text-anchor="end" transform="rotate(-38 ${cx} ${padT + plotH + 12})" fill="${isSel ? '#2563eb' : 'var(--text-muted)'}" font-size="9" font-weight="${isSel ? '900' : '600'}" style="cursor:pointer" onclick="selectDateFromChart('${d.date}')">${d.short_date}</text>`;
    });

    if (showCumm) {
      const planPts = days.map((d: any, idx: number) => {
        const cx = padL + idx * stepX + stepX / 2;
        const py = padT + plotH - Math.min(plotH, (d.cum_plan / leftAxisRawMax) * plotH);
        return { x: cx, y: py, val: d.cum_plan, disp: d.display_date, date: d.date };
      });

      svg += `<polyline fill="none" stroke="#17365d" stroke-width="2.5" points="${planPts.map((p: any) => `${p.x},${p.y}`).join(" ")}"/>`;
      planPts.forEach((p: any) => {
        svg += `<circle cx="${p.x}" cy="${p.y}" r="3.4" fill="#facc15" stroke="#17365d" stroke-width="1.4" style="cursor:pointer" onclick="selectDateFromChart('${p.date}')">
          <title>${p.disp} | Cumm. Plan: ${isVal ? fmtVal(p.val) : fmtQty(p.val)}</title>
        </circle>`;
        if (days.length <= 32 && p.val > 0) {
          svg += `<text x="${p.x}" y="${Math.max(padT + 9, p.y - 7)}" text-anchor="middle" fill="var(--text-main)" font-size="8.5" font-weight="700">${fmtLabel(p.val)}</text>`;
        }
      });

      const actPts = days
        .map((d: any, idx: number) => {
          if (!d.is_elapsed || d.cum_act === null) return null;
          const cx = padL + idx * stepX + stepX / 2;
          const py = padT + plotH - Math.min(plotH, (d.cum_act / leftAxisRawMax) * plotH);
          return { x: cx, y: py, val: d.cum_act, disp: d.display_date, date: d.date };
        })
        .filter(Boolean);

      if (actPts.length > 0) {
        svg += `<polyline fill="none" stroke="#2563eb" stroke-width="2.8" points="${actPts.map((p: any) => `${p.x},${p.y}`).join(" ")}"/>`;
        actPts.forEach((p: any) => {
          svg += `<circle cx="${p.x}" cy="${p.y}" r="3.6" fill="#ffffff" stroke="#2563eb" stroke-width="1.8" style="cursor:pointer" onclick="selectDateFromChart('${p.date}')">
            <title>${p.disp} | Cumm. Actual: ${isVal ? fmtVal(p.val) : fmtQty(p.val)}</title>
          </circle>`;
          if (p.val > 0) {
            svg += `<text x="${p.x}" y="${Math.min(padT + plotH - 4, p.y + 13)}" text-anchor="middle" fill="#2563eb" font-size="8.5" font-weight="900">${fmtLabel(p.val)}</text>`;
          }
        });
      }
    }

    const legY = h - 8;
    let lx = padL + plotW * 0.1;
    if (showCumm) {
      svg += `
        <line x1="${lx}" y1="${legY - 4}" x2="${lx + 22}" y2="${legY - 4}" stroke="#17365d" stroke-width="2.5"/>
        <circle cx="${lx + 11}" cy="${legY - 4}" r="3.2" fill="#facc15" stroke="#17365d" stroke-width="1.3"/>
        <text x="${lx + 27}" y="${legY - 1}" fill="var(--text-main)" font-size="10.5" font-weight="800">Cumm. Plan (Line)</text>
      `;
      lx += 145;
      svg += `
        <line x1="${lx}" y1="${legY - 4}" x2="${lx + 22}" y2="${legY - 4}" stroke="#2563eb" stroke-width="2.8"/>
        <circle cx="${lx + 11}" cy="${legY - 4}" r="3.2" fill="#ffffff" stroke="#2563eb" stroke-width="1.6"/>
        <text x="${lx + 27}" y="${legY - 1}" fill="var(--text-main)" font-size="10.5" font-weight="800">Cumm. Actual (Line)</text>
      `;
      lx += 155;
    }
    if (showDaily) {
      svg += `
        <line x1="${lx}" y1="${legY - 4}" x2="${lx + 22}" y2="${legY - 4}" stroke="#ea580c" stroke-width="2.4"/>
        <circle cx="${lx + 11}" cy="${legY - 4}" r="2.8" fill="#ea580c"/>
        <text x="${lx + 27}" y="${legY - 1}" fill="var(--text-main)" font-size="10.5" font-weight="800">Daily Plan (Straight Line)</text>
      `;
      lx += 175;
      svg += `
        <rect x="${lx}" y="${legY - 9}" width="14" height="9" fill="#bae6fd" stroke="#38bdf8" stroke-width="1" rx="1.5"/>
        <text x="${lx + 19}" y="${legY - 1}" fill="var(--text-main)" font-size="10.5" font-weight="800">Daily Actual (Bar)</text>
      `;
    }

    svg += `</svg>`;
    box.innerHTML = svg;
  }

  function selectDateFromChart(dateStr: string) {
    const sel = document.getElementById("sel-top-date") as HTMLSelectElement | null;
    if (sel) sel.value = dateStr;
    STATE.selectedDate = dateStr;
    renderAll();
  }

  function renderExecIIHalves(_snap: any, filteredParts: any[]) {
    const q = ((document.getElementById("inp-qty-search") as HTMLInputElement | null)?.value || "").trim().toLowerCase();
    const showProrata = STATE.planMode === "BOTH" || STATE.planMode === "PRORATA";
    const map: Record<string, any> = {};

    filteredParts.forEach(r => {
      if (q && !r.mf.toLowerCase().includes(q)) return;
      if (!map[r.mf]) {
        map[r.mf] = {
          mf: r.mf,
          is_machining: r.is_machining,
          tot_month_plan_q: 0, tot_month_plan_v: 0,
          day_plan_q: 0, day_plan_v: 0,
          day_act_q: 0, day_act_v: 0,
          cumm_plan_q: 0, cumm_plan_v: 0,
          prorata_q: 0, prorata_v: 0,
          cumm_act_q: 0, cumm_act_v: 0,
          delta_day_q: 0, delta_day_v: 0,
          delta_cumm_q: 0, delta_cumm_v: 0,
          cur_rate_q: 0, cur_rate_v: 0,
          ask_rate_q: 0, ask_rate_v: 0,
        };
      }
      const g = map[r.mf];
      g.tot_month_plan_q += r.tot_month_plan_q;
      g.tot_month_plan_v += r.tot_month_plan_v;
      g.day_plan_q += r.day_plan_q;
      g.day_plan_v += r.day_plan_v;
      g.day_act_q += r.day_act_q;
      g.day_act_v += r.day_act_v;
      g.cumm_plan_q += r.cumm_plan_q;
      g.cumm_plan_v += r.cumm_plan_v;
      g.prorata_q += r.prorata_q;
      g.prorata_v += r.prorata_v;
      g.cumm_act_q += r.cumm_act_q;
      g.cumm_act_v += r.cumm_act_v;
      g.delta_day_q += r.delta_day_q;
      g.delta_day_v += r.delta_day_v;
      g.delta_cumm_q += r.delta_cumm_q;
      g.delta_cumm_v += r.delta_cumm_v;
      g.cur_rate_q += r.cur_rate_q;
      g.cur_rate_v += r.cur_rate_v;
      g.ask_rate_q += r.ask_rate_q;
      g.ask_rate_v += r.ask_rate_v;
    });

    const baseList = Object.values(map).map((g: any) => {
      const refQ = (STATE.planMode === "PRORATA" || g.is_machining) ? g.prorata_q : g.cumm_plan_q;
      const refV = (STATE.planMode === "PRORATA" || g.is_machining) ? g.prorata_v : g.cumm_plan_v;
      g.ach_q_pct = refQ > 0 ? (g.cumm_act_q / refQ * 100) : (g.cumm_act_q > 0 ? 100 : 0);
      g.ach_v_pct = refV > 0 ? (g.cumm_act_v / refV * 100) : (g.cumm_act_v > 0 ? 100 : 0);
      return g;
    });

    const qtyRows = sortArray(baseList, "qty");
    const thQty = document.getElementById("th-exec-qty");
    if (thQty) {
      thQty.innerHTML = `
        <tr>
          <th onclick="setSort('qty','mf')">Mini Factory ${sortIcon('qty','mf')}</th>
          <th class="num" onclick="setSort('qty','tot_month_plan_q')">Month Plan ${sortIcon('qty','tot_month_plan_q')}</th>
          <th class="num" onclick="setSort('qty','day_plan_q')">Day Plan ${sortIcon('qty','day_plan_q')}</th>
          <th class="num" onclick="setSort('qty','day_act_q')">Day Actual ${sortIcon('qty','day_act_q')}</th>
          <th class="num" onclick="setSort('qty','cumm_plan_q')">Cumm Plan ${sortIcon('qty','cumm_plan_q')}</th>
          ${showProrata ? `<th class="num" onclick="setSort('qty','prorata_q')">Prorata Plan ${sortIcon('qty','prorata_q')}</th>` : ''}
          <th class="num" onclick="setSort('qty','cumm_act_q')">Cumm Actual ${sortIcon('qty','cumm_act_q')}</th>
          <th class="num" onclick="setSort('qty','delta_cumm_q')">Cumm Delta ${sortIcon('qty','delta_cumm_q')}</th>
          <th class="num" onclick="setSort('qty','ach_q_pct')">Ach % ${sortIcon('qty','ach_q_pct')}</th>
          <th class="num" onclick="setSort('qty','cur_rate_q')">Cur Rate/d ${sortIcon('qty','cur_rate_q')}</th>
          <th class="num" onclick="setSort('qty','ask_rate_q')">Ask Rate/d ${sortIcon('qty','ask_rate_q')}</th>
        </tr>
      `;
    }

    const tbQty = document.getElementById("tb-exec-qty");
    if (tbQty) {
      tbQty.innerHTML = "";
      let tMQ = 0, tDPQ = 0, tDAQ = 0, tCPQ = 0, tPrQ = 0, tCAQ = 0, tCDQ = 0, tCRQ = 0, tARQ = 0;

      qtyRows.forEach(g => {
        tMQ += g.tot_month_plan_q;
        tDPQ += g.day_plan_q;
        tDAQ += g.day_act_q;
        tCPQ += g.cumm_plan_q;
        tPrQ += g.prorata_q;
        tCAQ += g.cumm_act_q;
        tCDQ += g.delta_cumm_q;
        tCRQ += g.cur_rate_q;
        tARQ += g.ask_rate_q;

        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><span class="clickable-cell" onclick="drillToMiniFactory('${g.mf.replace(/'/g, "\\'")}')">${escHtml(g.mf)}</span></td>
          <td class="num">${fmtQty(g.tot_month_plan_q)}</td>
          <td class="num" style="color:var(--blue);font-weight:700">${fmtQty(g.day_plan_q)}</td>
          <td class="num" style="color:var(--green);font-weight:800">${fmtQty(g.day_act_q)}</td>
          <td class="num">${fmtQty(g.cumm_plan_q)}</td>
          ${showProrata ? `<td class="num">${fmtQty(g.prorata_q)}</td>` : ''}
          <td class="num" style="font-weight:800">${fmtQty(g.cumm_act_q)}</td>
          <td class="num" style="color:${g.delta_cumm_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${g.delta_cumm_q >= 0 ? '+' : ''}${fmtQty(g.delta_cumm_q)}</td>
          <td class="num"><span class="pill ${getPlanActualBadgeClass(g.cumm_act_q, (STATE.planMode === 'PRORATA' || g.is_machining) ? g.prorata_q : g.cumm_plan_q)}">${g.ach_q_pct.toFixed(1)}%</span></td>
          <td class="num" style="color:var(--cyan);font-weight:700">${fmtDec(g.cur_rate_q)}</td>
          <td class="num" style="color:var(--amber);font-weight:700">${fmtDec(g.ask_rate_q)}</td>
        `;
        tbQty.appendChild(tr);
      });

      const refTotQ = STATE.planMode === "PRORATA" ? tPrQ : tCPQ;
      const totAchQ = refTotQ > 0 ? (tCAQ / refTotQ * 100) : 0;
      const tfQty = document.getElementById("tf-exec-qty");
      if (tfQty) {
        tfQty.innerHTML = `
          <tr>
            <td>TOTAL (${qtyRows.length} MF)</td>
            <td class="num">${fmtQty(tMQ)}</td>
            <td class="num">${fmtQty(tDPQ)}</td>
            <td class="num">${fmtQty(tDAQ)}</td>
            <td class="num">${fmtQty(tCPQ)}</td>
            ${showProrata ? `<td class="num">${fmtQty(tPrQ)}</td>` : ''}
            <td class="num">${fmtQty(tCAQ)}</td>
            <td class="num" style="color:${tCDQ >= 0 ? 'var(--green)' : 'var(--red)'}">${tCDQ >= 0 ? '+' : ''}${fmtQty(tCDQ)}</td>
            <td class="num">${totAchQ.toFixed(1)}%</td>
            <td class="num">${fmtDec(tCRQ)}</td>
            <td class="num">${fmtDec(tARQ)}</td>
          </tr>
        `;
      }
    }

    const valListNoMach = baseList.filter(g => !g.is_machining);
    const valRows = sortArray(valListNoMach, "val");

    const thVal = document.getElementById("th-exec-val");
    if (thVal) {
      thVal.innerHTML = `
        <tr>
          <th onclick="setSort('val','mf')">Mini Factory ${sortIcon('val','mf')}</th>
          <th class="num" onclick="setSort('val','tot_month_plan_v')">Month Val ${sortIcon('val','tot_month_plan_v')}</th>
          <th class="num" onclick="setSort('val','day_plan_v')">Day Plan Val ${sortIcon('val','day_plan_v')}</th>
          <th class="num" onclick="setSort('val','day_act_v')">Day Act Val ${sortIcon('val','day_act_v')}</th>
          <th class="num" onclick="setSort('val','cumm_plan_v')">Cumm Plan Val ${sortIcon('val','cumm_plan_v')}</th>
          ${showProrata ? `<th class="num" onclick="setSort('val','prorata_v')">Prorata Val ${sortIcon('val','prorata_v')}</th>` : ''}
          <th class="num" onclick="setSort('val','cumm_act_v')">Cumm Act Val ${sortIcon('val','cumm_act_v')}</th>
          <th class="num" onclick="setSort('val','delta_cumm_v')">Cumm Delta Val ${sortIcon('val','delta_cumm_v')}</th>
          <th class="num" onclick="setSort('val','ach_v_pct')">Ach % ${sortIcon('val','ach_v_pct')}</th>
          <th class="num" onclick="setSort('val','cur_rate_v')">Cur Val/d ${sortIcon('val','cur_rate_v')}</th>
          <th class="num" onclick="setSort('val','ask_rate_v')">Ask Val/d ${sortIcon('val','ask_rate_v')}</th>
        </tr>
      `;
    }

    const tbVal = document.getElementById("tb-exec-val");
    if (tbVal) {
      tbVal.innerHTML = "";
      let tMV = 0, tDPV = 0, tDAV = 0, tCPV = 0, tPrV = 0, tCAV = 0, tCDV = 0, tCRV = 0, tARV = 0;

      valRows.forEach(g => {
        tMV += g.tot_month_plan_v;
        tDPV += g.day_plan_v;
        tDAV += g.day_act_v;
        tCPV += g.cumm_plan_v;
        tPrV += g.prorata_v;
        tCAV += g.cumm_act_v;
        tCDV += g.delta_cumm_v;
        tCRV += g.cur_rate_v;
        tARV += g.ask_rate_v;

        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><span class="clickable-cell" onclick="drillToMiniFactory('${g.mf.replace(/'/g, "\\'")}')">${escHtml(g.mf)}</span></td>
          <td class="num">${fmtVal(g.tot_month_plan_v)}</td>
          <td class="num" style="color:var(--blue);font-weight:700">${fmtVal(g.day_plan_v)}</td>
          <td class="num" style="color:var(--green);font-weight:800">${fmtVal(g.day_act_v)}</td>
          <td class="num">${fmtVal(g.cumm_plan_v)}</td>
          ${showProrata ? `<td class="num">${fmtVal(g.prorata_v)}</td>` : ''}
          <td class="num" style="font-weight:800">${fmtVal(g.cumm_act_v)}</td>
          <td class="num" style="color:${g.delta_cumm_v >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${g.delta_cumm_v >= 0 ? '+' : ''}${fmtVal(g.delta_cumm_v)}</td>
          <td class="num"><span class="pill ${getPlanActualBadgeClass(g.cumm_act_v, STATE.planMode === 'PRORATA' ? g.prorata_v : g.cumm_plan_v)}">${g.ach_v_pct.toFixed(1)}%</span></td>
          <td class="num" style="color:var(--cyan);font-weight:700">${fmtVal(g.cur_rate_v)}</td>
          <td class="num" style="color:var(--amber);font-weight:700">${fmtVal(g.ask_rate_v)}</td>
        `;
        tbVal.appendChild(tr);
      });

      const refTotV = STATE.planMode === "PRORATA" ? tPrV : tCPV;
      const totAchV = refTotV > 0 ? (tCAV / refTotV * 100) : 0;
      const tfVal = document.getElementById("tf-exec-val");
      if (tfVal) {
        tfVal.innerHTML = `
          <tr>
            <td>TOTAL (${valRows.length} MF)</td>
            <td class="num">${fmtVal(tMV)}</td>
            <td class="num">${fmtVal(tDPV)}</td>
            <td class="num">${fmtVal(tDAV)}</td>
            <td class="num">${fmtVal(tCPV)}</td>
            ${showProrata ? `<td class="num">${fmtVal(tPrV)}</td>` : ''}
            <td class="num">${fmtVal(tCAV)}</td>
            <td class="num" style="color:${tCDV >= 0 ? 'var(--green)' : 'var(--red)'}">${tCDV >= 0 ? '+' : ''}${fmtVal(tCDV)}</td>
            <td class="num">${totAchV.toFixed(1)}%</td>
            <td class="num">${fmtVal(tCRV)}</td>
            <td class="num">${fmtVal(tARV)}</td>
          </tr>
        `;
      }
    }

    const tb4mStrip = document.getElementById("tb-exec-4m-strip");
    if (tb4mStrip) {
      tb4mStrip.innerHTML = "";
      qtyRows.forEach(g => {
        const mfDevs = DEV_LIST.filter(d => d["Mini Factory"] === g.mf);
        const mfKey = `MF::${g.mf}::ALL`;

        if (mfDevs.length === 0) {
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td style="font-weight:800">${escHtml(g.mf)}</td>
            <td class="num" style="color:${g.delta_day_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:700">${g.delta_day_q >= 0 ? '+' : ''}${fmtQty(g.delta_day_q)}</td>
            <td class="num" style="color:${g.delta_cumm_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${g.delta_cumm_q >= 0 ? '+' : ''}${fmtQty(g.delta_cumm_q)}</td>
            <td class="num" style="color:${g.delta_cumm_v >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${g.is_machining ? '--' : ((g.delta_cumm_v >= 0 ? '+' : '') + fmtVal(g.delta_cumm_v))}</td>
            <td class="center">--</td>
            <td class="wrap-cell" style="color:var(--text-muted)">--</td>
            <td class="wrap-cell" style="color:var(--text-muted)">--</td>
            <td>--</td>
            <td>--</td>
            <td class="center">--</td>
            <td class="center">--</td>
            <td class="center">
              <button class="btn-log" onclick="openNew4MModal('${mfKey}', 'MF', '${g.mf.replace(/'/g, "\\'")}', 'ALL', 'Mini Factory Summary')">+ Add 4M</button>
            </td>
          `;
          tb4mStrip.appendChild(tr);
        } else {
          mfDevs.forEach((dev, idx) => {
            const m4Badge = dev["4M Category"]
              ? `<span class="m4-badge m4-${escHtml(dev["4M Category"])}">${escHtml(dev["4M Category"])}</span>`
              : `--`;
            const recBadge = dev["Recoverable"] === "Yes"
              ? `<span class="rec-yes">Yes</span>`
              : (dev["Recoverable"] === "No" ? `<span class="rec-no">No</span>` : `--`);
            const escVal = dev["Escalation"] && dev["Escalation"] !== "None"
              ? `<span class="esc-badge">${escHtml(dev["Escalation"])}</span>`
              : `<span class="esc-none">None</span>`;
            const partTag = dev["Product Number"] && dev["Product Number"] !== "ALL"
              ? `<div style="font-size:9.5px;color:var(--blue);font-weight:700">[Part: ${escHtml(dev["Product Number"])}]</div>`
              : "";

            const tr = document.createElement("tr");
            tr.innerHTML = `
              <td style="font-weight:800">${idx === 0 ? escHtml(g.mf) : `<span style="color:var(--text-muted)">↳ ${escHtml(g.mf)} (#${idx + 1})</span>`}</td>
              <td class="num" style="color:${g.delta_day_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:700">${idx === 0 ? ((g.delta_day_q >= 0 ? '+' : '') + fmtQty(g.delta_day_q)) : ''}</td>
              <td class="num" style="color:${g.delta_cumm_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${idx === 0 ? ((g.delta_cumm_q >= 0 ? '+' : '') + fmtQty(g.delta_cumm_q)) : ''}</td>
              <td class="num" style="color:${g.delta_cumm_v >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${idx === 0 ? (g.is_machining ? '--' : ((g.delta_cumm_v >= 0 ? '+' : '') + fmtVal(g.delta_cumm_v))) : ''}</td>
              <td class="center">${m4Badge}</td>
              <td class="wrap-cell">${partTag}${escHtml(dev["Issues"] || "--")}</td>
              <td class="wrap-cell">${escHtml(dev["Action Taken"] || "--")}</td>
              <td>${escHtml(dev["Responsible"] || "--")}</td>
              <td style="white-space:nowrap">${escHtml(dev["Target Date"] || "--")}</td>
              <td class="center">${recBadge}</td>
              <td class="center">${escVal}</td>
              <td class="center" style="white-space:nowrap">
                <button class="btn-edit" onclick="openEdit4MModal('${escHtml(dev.Entry_ID)}')">Edit</button>
                <button class="btn-log" onclick="openNew4MModal('${mfKey}', 'MF', '${g.mf.replace(/'/g, "\\'")}', 'ALL', 'Mini Factory Summary')">+4M</button>
              </td>
            `;
            tb4mStrip.appendChild(tr);
          });
        }
      });
    }
  }

  function renderPartsTable(snap: any, filteredParts: any[]) {
    const q = ((document.getElementById("inp-part-search") as HTMLInputElement | null)?.value || "").trim().toLowerCase();
    const showProrata = STATE.planMode === "BOTH" || STATE.planMode === "PRORATA";

    const hdrTitle = document.getElementById("parts-hdr-title");
    if (hdrTitle) {
      hdrTitle.textContent = `Product-Wise Day & Cumulative Plan vs Actual (${snap.displayDate}) — ${STATE.mf === "ALL" ? "All Mini Factories" : STATE.mf}`;
    }

    let rows = filteredParts.filter(r => {
      if (STATE.partFilter === "DAY_ACT" && r.day_plan_q <= 0 && r.day_act_q <= 0) return false;
      if (STATE.partFilter === "GAP" && r.delta_cumm_q >= 0) return false;
      if (STATE.partFilter === "LOGGED" && (!r.devs || r.devs.length === 0)) return false;
      if (q) {
        const devText = (r.devs || []).map((d: any) => `${d.Issues} ${d["Action Taken"]} ${d.Responsible} ${d.Escalation}`).join(" ");
        const hay = `${r.mf} ${r.part} ${r.name} ${devText}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    rows = sortArray(rows, "parts");

    const thParts = document.getElementById("th-parts");
    if (thParts) {
      thParts.innerHTML = `
        <tr>
          <th onclick="setSort('parts','mf')">Mini Factory ${sortIcon('parts','mf')}</th>
          <th onclick="setSort('parts','part')">Product Number ${sortIcon('parts','part')}</th>
          <th onclick="setSort('parts','name')">Product Name ${sortIcon('parts','name')}</th>
          <th class="num" onclick="setSort('parts','unit_price')">Unit Price ${sortIcon('parts','unit_price')}</th>
          <th class="num" onclick="setSort('parts','tot_month_plan_q')">Month Plan ${sortIcon('parts','tot_month_plan_q')}</th>
          <th class="num" onclick="setSort('parts','day_plan_q')">Day Plan ${sortIcon('parts','day_plan_q')}</th>
          <th class="num" onclick="setSort('parts','day_act_q')">Day Actual ${sortIcon('parts','day_act_q')}</th>
          <th class="num" onclick="setSort('parts','cumm_plan_q')">Cumm Plan ${sortIcon('parts','cumm_plan_q')}</th>
          ${showProrata ? `<th class="num" onclick="setSort('parts','prorata_q')">Prorata Plan ${sortIcon('parts','prorata_q')}</th>` : ''}
          <th class="num" onclick="setSort('parts','cumm_act_q')">Cumm Actual ${sortIcon('parts','cumm_act_q')}</th>
          <th class="num" onclick="setSort('parts','delta_cumm_q')">Cumm Delta ${sortIcon('parts','delta_cumm_q')}</th>
          <th class="num" onclick="setSort('parts','cumm_act_v')">Cumm Act Val ${sortIcon('parts','cumm_act_v')}</th>
          <th class="num" onclick="setSort('parts','delta_cumm_v')">Cumm Delta Val ${sortIcon('parts','delta_cumm_v')}</th>
          <th class="num" onclick="setSort('parts','ach_cumm_pct')">Ach % ${sortIcon('parts','ach_cumm_pct')}</th>
          <th>4M Issues, Action Plan &amp; Escalation</th>
          <th class="center">4M Input</th>
        </tr>
      `;
    }

    const tbody = document.getElementById("tb-parts");
    if (!tbody) return;
    tbody.innerHTML = "";
    let tMQ = 0, tDPQ = 0, tDAQ = 0, tCPQ = 0, tPrQ = 0, tCAQ = 0, tCDQ = 0, tCAV = 0, tCDV = 0;

    rows.forEach(r => {
      tMQ += r.tot_month_plan_q;
      tDPQ += r.day_plan_q;
      tDAQ += r.day_act_q;
      tCPQ += r.cumm_plan_q;
      tPrQ += r.prorata_q;
      tCAQ += r.cumm_act_q;
      tCDQ += r.delta_cumm_q;
      tCAV += r.cumm_act_v;
      tCDV += r.delta_cumm_v;

      const devHtml = (r.devs && r.devs.length > 0)
        ? r.devs.map((d: any) => `
            <div style="margin-bottom:5px;padding-bottom:4px;border-bottom:1px dashed var(--border);">
              <span class="m4-badge m4-${escHtml(d["4M Category"])}">${escHtml(d["4M Category"])}</span>
              ${d.Escalation && d.Escalation !== "None" ? `<span class="esc-badge">Esc: ${escHtml(d.Escalation)}</span>` : ""}
              <button class="btn-edit" style="margin-left:4px;" onclick="openEdit4MModal('${escHtml(d.Entry_ID)}')">Edit</button>
              <div style="margin-top:2px;"><strong>Issue:</strong> ${escHtml(d.Issues)}</div>
              <div><strong>Action:</strong> ${escHtml(d["Action Taken"])} (${escHtml(d.Responsible)}, ${escHtml(d["Target Date"])})</div>
            </div>
          `).join("")
        : `<span style="color:var(--text-muted)">--</span>`;

      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escHtml(r.mf)}</td>
        <td style="font-weight:800">${escHtml(r.part)}</td>
        <td>${escHtml(r.name)}</td>
        <td class="num">₹${r.unit_price.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
        <td class="num">${fmtQty(r.tot_month_plan_q)}</td>
        <td class="num" style="color:var(--blue);font-weight:700">${fmtQty(r.day_plan_q)}</td>
        <td class="num" style="color:var(--green);font-weight:800">${fmtQty(r.day_act_q)}</td>
        <td class="num">${fmtQty(r.cumm_plan_q)}</td>
        ${showProrata ? `<td class="num">${fmtQty(r.prorata_q)}</td>` : ''}
        <td class="num" style="font-weight:800">${fmtQty(r.cumm_act_q)}</td>
        <td class="num" style="color:${r.delta_cumm_q >= 0 ? 'var(--green)' : 'var(--red)'};font-weight:800">${r.delta_cumm_q >= 0 ? '+' : ''}${fmtQty(r.delta_cumm_q)}</td>
        <td class="num" style="font-weight:800">${fmtVal(r.cumm_act_v)}</td>
        <td class="num" style="color:${r.delta_cumm_v >= 0 ? 'var(--green)' : 'var(--red)'}">${r.delta_cumm_v >= 0 ? '+' : ''}${fmtVal(r.delta_cumm_v)}</td>
        <td class="num">${r.ach_cumm_pct.toFixed(1)}%</td>
        <td class="wrap-cell">${devHtml}</td>
        <td class="center">
          <button class="btn-log" onclick="openNew4MModal('${r.key.replace(/'/g, "\\'")}', 'PART', '${r.mf.replace(/'/g, "\\'")}', '${r.part.replace(/'/g, "\\'")}', '${r.name.replace(/'/g, "\\'")}')">+ Add 4M</button>
        </td>
      `;
      tbody.appendChild(tr);
    });

    const refTot = STATE.planMode === "PRORATA" ? tPrQ : tCPQ;
    const totAch = refTot > 0 ? (tCAQ / refTot * 100) : 0;
    const tfParts = document.getElementById("tf-parts");
    if (tfParts) {
      tfParts.innerHTML = `
        <tr>
          <td colspan="4">TOTAL (${rows.length} Products)</td>
          <td class="num">${fmtQty(tMQ)}</td>
          <td class="num">${fmtQty(tDPQ)}</td>
          <td class="num">${fmtQty(tDAQ)}</td>
          <td class="num">${fmtQty(tCPQ)}</td>
          ${showProrata ? `<td class="num">${fmtQty(tPrQ)}</td>` : ''}
          <td class="num">${fmtQty(tCAQ)}</td>
          <td class="num" style="color:${tCDQ >= 0 ? 'var(--green)' : 'var(--red)'}">${tCDQ >= 0 ? '+' : ''}${fmtQty(tCDQ)}</td>
          <td class="num">${fmtVal(tCAV)}</td>
          <td class="num" style="color:${tCDV >= 0 ? 'var(--green)' : 'var(--red)'}">${tCDV >= 0 ? '+' : ''}${fmtVal(tCDV)}</td>
          <td class="num">${totAch.toFixed(1)}%</td>
          <td colspan="2"></td>
        </tr>
      `;
    }
  }

  function render4MTab(snapOpt?: any) {
    const snap = snapOpt || computeMetricsForSelectedDate();
    const f4m = (document.getElementById("sel-4m-filter") as HTMLSelectElement | null)?.value || "ALL";
    const fRec = (document.getElementById("sel-rec-filter") as HTMLSelectElement | null)?.value || "ALL";

    const th4m = document.getElementById("th-4m");
    if (th4m) {
      th4m.innerHTML = `
        <tr>
          <th onclick="setSort('m4','Level')">Level ${sortIcon('m4','Level')}</th>
          <th onclick="setSort('m4','Mini Factory')">Mini Factory ${sortIcon('m4','Mini Factory')}</th>
          <th onclick="setSort('m4','Product Number')">Product Number ${sortIcon('m4','Product Number')}</th>
          <th onclick="setSort('m4','Product Name')">Product Name ${sortIcon('m4','Product Name')}</th>
          <th class="num" onclick="setSort('m4','delta_q')">Cumm Delta (Qty) ${sortIcon('m4','delta_q')}</th>
          <th class="num" onclick="setSort('m4','delta_v')">Cumm Delta Val ${sortIcon('m4','delta_v')}</th>
          <th class="center" onclick="setSort('m4','4M Category')">4M Category ${sortIcon('m4','4M Category')}</th>
          <th onclick="setSort('m4','Issues')">Issues ${sortIcon('m4','Issues')}</th>
          <th onclick="setSort('m4','Action Taken')">Action Taken ${sortIcon('m4','Action Taken')}</th>
          <th onclick="setSort('m4','Responsible')">Responsible ${sortIcon('m4','Responsible')}</th>
          <th onclick="setSort('m4','Target Date')">Target Date ${sortIcon('m4','Target Date')}</th>
          <th class="center" onclick="setSort('m4','Recoverable')">Recoverable? ${sortIcon('m4','Recoverable')}</th>
          <th class="center" onclick="setSort('m4','Escalation')">Escalation ${sortIcon('m4','Escalation')}</th>
          <th class="center">Edit</th>
        </tr>
      `;
    }

    const partLookup: Record<string, any> = {};
    snap.parts.forEach((p: any) => { partLookup[p.key] = p; });

    let allDevs = DEV_LIST.filter(d => {
      if (!d["Mini Factory"] || ["YES", "NO", "UNMAPPED", "UNMAPPED MF"].includes(d["Mini Factory"].toUpperCase())) return false;
      if (STATE.mf !== "ALL" && d["Mini Factory"] !== STATE.mf) return false;
      if (f4m !== "ALL" && d["4M Category"] !== f4m) return false;
      if (fRec !== "ALL" && d["Recoverable"] !== fRec) return false;
      return true;
    }).map(d => {
      const p = partLookup[d.Key] || { delta_cumm_q: 0, delta_cumm_v: 0 };
      return { ...d, delta_q: p.delta_cumm_q, delta_v: p.delta_cumm_v };
    });

    allDevs = sortArray(allDevs, "m4");
    const tbody = document.getElementById("tb-4m");
    if (!tbody) return;
    tbody.innerHTML = "";

    if (allDevs.length === 0) {
      tbody.innerHTML = `<tr><td colspan="14" class="center" style="padding:18px;color:var(--text-muted)">No 4M deviation entries logged yet. Click '+ Add 4M' on any row to add user inputs.</td></tr>`;
      draw4MSplitChart();
      return;
    }

    allDevs.forEach(d => {
      const m4Html = d["4M Category"] ? `<span class="m4-badge m4-${escHtml(d["4M Category"])}">${escHtml(d["4M Category"])}</span>` : "--";
      const recHtml = d["Recoverable"] === "Yes"
        ? `<span class="rec-yes">Yes</span>`
        : `<span class="rec-no">No</span>`;
      const escHtmlBadge = d["Escalation"] && d["Escalation"] !== "None"
        ? `<span class="esc-badge">${escHtml(d["Escalation"])}</span>`
        : `<span class="esc-none">None</span>`;

      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><span class="pill blue">${escHtml(d["Level"] || "PART")}</span></td>
        <td>${escHtml(d["Mini Factory"])}</td>
        <td style="font-weight:800">${escHtml(d["Product Number"])}</td>
        <td>${escHtml(d["Product Name"])}</td>
        <td class="num" style="color:var(--red);font-weight:800">${fmtQty(d.delta_q)}</td>
        <td class="num" style="color:var(--red);font-weight:800">${fmtVal(d.delta_v)}</td>
        <td class="center">${m4Html}</td>
        <td class="wrap-cell">${escHtml(d["Issues"])}</td>
        <td class="wrap-cell">${escHtml(d["Action Taken"])}</td>
        <td>${escHtml(d["Responsible"])}</td>
        <td style="white-space:nowrap">${escHtml(d["Target Date"])}</td>
        <td class="center">${recHtml}</td>
        <td class="center">${escHtmlBadge}</td>
        <td class="center">
          <button class="btn-edit" onclick="openEdit4MModal('${escHtml(d.Entry_ID)}')">Edit</button>
        </td>
      `;
      tbody.appendChild(tr);
    });

    draw4MSplitChart();
  }

  function draw4MSplitChart() {
    const box = document.getElementById("chart-4m-split");
    if (!box) return;
    const counts: Record<string, number> = { Man: 0, Machine: 0, Material: 0, Method: 0 };
    DEV_LIST.forEach(d => {
      if (STATE.mf !== "ALL" && d["Mini Factory"] !== STATE.mf) return;
      const c = d["4M Category"];
      if (counts[c] !== undefined) counts[c]++;
    });

    const cats = [
      { k: "Man", c: "#2563eb" },
      { k: "Machine", c: "#dc2626" },
      { k: "Material", c: "#d97706" },
      { k: "Method", c: "#7c3aed" },
    ];
    const maxC = Math.max(1, ...Object.values(counts));

    let html = `<div style="padding:16px;display:flex;flex-direction:column;gap:14px;height:100%;justify-content:center">`;
    cats.forEach(item => {
      const cnt = counts[item.k];
      const pct = (cnt / maxC) * 100;
      html += `
        <div>
          <div style="display:flex;justify-content:space-between;font-weight:800;margin-bottom:4px">
            <span>${item.k}</span>
            <span>${cnt} Issues</span>
          </div>
          <div style="height:12px;background:var(--bg-input);border-radius:6px;overflow:hidden;border:1px solid var(--border)">
            <div style="width:${pct}%;height:100%;background:${item.c}"></div>
          </div>
        </div>
      `;
    });
    html += `</div>`;
    box.innerHTML = html;
  }

  function renderRMPMSchedule() {
    const rmpm = DATA?.rmpm;
    const tb = document.getElementById("tb-rmpm-sched");
    const th = document.getElementById("th-rmpm-sched");
    const wkBar = document.getElementById("rmpm-week-bar");
    if (!rmpm || !rmpm.available || !rmpm.part1 || rmpm.part1.length === 0) {
      if (tb) tb.innerHTML = `<tr><td colspan="12" class="center" style="padding:20px;color:var(--text-muted)">Critical_RMPM_Input.xlsx not found in Input folder.</td></tr>`;
      return;
    }

    const weeks = rmpm.weeks || [];
    const isWeekSummary = STATE.rmpmWeek === "ALL";
    const activeWeekObj = weeks.find((w: any) => w.id === STATE.rmpmWeek);

    const titleEl = document.getElementById("rmpm-sched-title");
    const btnDown = document.getElementById("btn-rmpm-drill-down");
    const btnUp = document.getElementById("btn-rmpm-drill-up");
    if (titleEl) {
      titleEl.textContent = isWeekSummary
        ? "Critical RMPM Receipt Monitoring — Week-Level Summary (Click any Week to Drill Down to Days)"
        : `Critical RMPM Receipt Monitoring — ${activeWeekObj ? activeWeekObj.range_label : STATE.rmpmWeek} (Daily Drill-Down)`;
    }
    if (btnDown) btnDown.style.display = isWeekSummary ? "inline-block" : "none";
    if (btnUp) btnUp.style.display = isWeekSummary ? "none" : "inline-block";

    if (wkBar) {
      let barHtml = `<span class="ctrl-lbl">Drill Level:</span>`;
      barHtml += `<button class="wk-pill ${isWeekSummary ? 'active' : ''}" onclick="setRMPMWeek('ALL')">📊 All Weeks Summary (W1–W${weeks.length})</button>`;
      weeks.forEach((w: any) => {
        barHtml += `<button class="wk-pill ${STATE.rmpmWeek === w.id ? 'active' : ''}" onclick="setRMPMWeek('${w.id}')">📅 ${w.range_label}</button>`;
      });
      wkBar.innerHTML = barHtml;
    }

    const suppF = (document.getElementById("sel-rmpm-supp") as HTMLSelectElement | null)?.value || "ALL";
    const remF = (document.getElementById("sel-rmpm-rem") as HTMLSelectElement | null)?.value || "ALL";
    const q = ((document.getElementById("inp-rmpm-search") as HTMLInputElement | null)?.value || "").trim().toLowerCase();

    const items = rmpm.part1.filter((it: any) => {
      if (suppF !== "ALL" && it.supplier !== suppF) return false;
      if (remF !== "ALL" && it.remark.toLowerCase() !== remF.toLowerCase()) return false;
      if (q && !`${it.part} ${it.desc} ${it.supplier} ${it.project} ${it.reason}`.toLowerCase().includes(q)) return false;
      return true;
    });

    let thHtml = `<tr>
      <th>Sr</th>
      <th>Part Number / Desc</th>
      <th>Supplier / Project</th>
      <th class="num">Commitment</th>
      <th class="num">Plant Stock (MB52)</th>
      <th>Metric</th>
      <th class="num">Status TD</th>`;

    if (isWeekSummary) {
      weeks.forEach((w: any) => {
        thHtml += `<th class="center" style="cursor:pointer;color:var(--blue);" title="Click to Drill Down into ${w.range_label}" onclick="setRMPMWeek('${w.id}')">${w.id} (${w.start_short}–${w.end_short}) ⬇</th>`;
      });
    } else {
      const dayCols = (rmpm.dates || []).filter((d: any) => d.week_id === STATE.rmpmWeek);
      dayCols.forEach((d: any) => {
        thHtml += `<th class="center ${d.is_sun ? 'sun-col' : ''}">${d.weekday}<br/>${d.short}</th>`;
      });
    }

    thHtml += `<th class="num">Month Total</th><th class="center">Remark</th><th>Reason &amp; Action Plan</th><th>Responsible</th></tr>`;
    if (th) th.innerHTML = thHtml;

    if (!tb) return;
    tb.innerHTML = "";
    items.forEach((it: any) => {
      const remBadge = it.remark.toLowerCase() === "critical"
        ? `<span class="pill red">Critical</span>`
        : `<span class="pill amber">${escHtml(it.remark)}</span>`;

      const buckets = isWeekSummary
        ? (it.weekly || [])
        : (it.daily || []).filter((d: any) => d.week_id === STATE.rmpmWeek);

      let r1 = `<tr>
        <td rowspan="3" class="center" style="font-weight:800">${it.sr}</td>
        <td style="font-weight:800;color:var(--blue)">${escHtml(it.part)}</td>
        <td style="font-weight:700">${escHtml(it.supplier)}</td>
        <td class="num">${fmtQty(it.commitment)}</td>
        <td class="num" style="font-weight:800">${fmtQty(it.stock)} <span style="font-size:8.5px;color:var(--text-muted)">(${it.stock_src})</span></td>
        <td style="font-weight:700">Plan</td>
        <td class="num" style="font-weight:700">${fmtQty(it.plan_td)}</td>`;
      buckets.forEach((b: any) => {
        r1 += `<td class="num ${b.is_sunday ? 'sun-col' : ''}">${fmtQty(b.plan)}</td>`;
      });
      r1 += `<td class="num" style="font-weight:800">${fmtQty(it.tot_plan)}</td>
        <td rowspan="3" class="center">${remBadge}<div style="font-size:9px;color:var(--text-muted);margin-top:3px;">Cov: ${it.coverage_days}d</div></td>
        <td rowspan="3" class="wrap-cell">
          ${it.reason ? `<div><strong>Reason:</strong> ${escHtml(it.reason)}</div>` : ""}
          ${it.action ? `<div><strong>Action:</strong> ${escHtml(it.action)}</div>` : (!it.reason ? '<span style="color:var(--text-muted)">--</span>' : "")}
        </td>
        <td rowspan="3">${escHtml(it.responsible || "--")}</td>
      </tr>`;

      let r2 = `<tr>
        <td>${escHtml(it.desc)}</td>
        <td style="color:var(--text-muted)">${escHtml(it.project)}</td>
        <td></td>
        <td style="font-size:9.5px;color:var(--text-muted)">${escHtml(it.subnote)}</td>
        <td style="font-weight:700;color:var(--green)">Actual</td>
        <td class="num" style="font-weight:800;color:var(--green)">${fmtQty(it.actual_td)}</td>`;
      buckets.forEach((b: any) => {
        const valStr = b.actual !== null ? fmtQty(b.actual) : "--";
        r2 += `<td class="num ${b.is_sunday ? 'sun-col' : ''}" style="font-weight:800;color:${b.actual > 0 ? 'var(--green)' : 'var(--text-muted)'}">${valStr}</td>`;
      });
      r2 += `<td class="num" style="font-weight:800">${fmtQty(it.tot_actual)}</td></tr>`;

      let r3 = `<tr style="border-bottom:2px solid var(--border)">
        <td colspan="4" style="font-size:9.5px;color:var(--text-muted)">TD Variance: <strong style="color:${it.var_td >= 0 ? 'var(--green)' : 'var(--red)'}">${it.var_td >= 0 ? '+' : ''}${fmtQty(it.var_td)}</strong></td>
        <td style="font-weight:800;color:var(--red)">Short/Excess</td>
        <td class="num" style="font-weight:800;color:${it.adherence_pct >= 95 ? 'var(--green)' : 'var(--red)'}">${it.adherence_pct.toFixed(1)}%</td>`;
      buckets.forEach((b: any) => {
        r3 += `<td class="num ${b.is_sunday ? 'sun-col' : ''}" style="font-weight:800;color:${b.cum_var >= 0 ? 'var(--green)' : 'var(--red)'}">${b.cum_var >= 0 ? '+' : ''}${fmtQty(b.cum_var)}</td>`;
      });
      r3 += `<td class="num" style="font-weight:800;color:${it.var_td >= 0 ? 'var(--green)' : 'var(--red)'}">${it.var_td >= 0 ? '+' : ''}${fmtQty(it.var_td)}</td></tr>`;

      tb.innerHTML += r1 + r2 + r3;
    });
  }

  function renderRMPMOtherSubtab() {
    const rmpm = DATA?.rmpm;
    if (!rmpm || !rmpm.available) return;

    const tb2 = document.getElementById("tb-rmpm-p2");
    if (tb2) {
      if ((rmpm.part2 || []).length === 0) {
        tb2.innerHTML = `<tr><td colspan="7" class="center" style="padding:14px;color:var(--text-muted)">No items in Sheet 2 (Additional_Critical_Parts).</td></tr>`;
      } else {
        tb2.innerHTML = rmpm.part2.map((p: any) => {
          const stBadge = p.status.toLowerCase() === "critical"
            ? `<span class="pill red">Critical</span>`
            : `<span class="pill amber">${escHtml(p.status)}</span>`;
          return `
            <tr>
              <td class="center" style="font-weight:800">${p.sr}</td>
              <td style="font-weight:800;color:var(--blue)">${escHtml(p.part)}</td>
              <td style="font-weight:700">${escHtml(p.desc)}</td>
              <td>${escHtml(p.supplier)}</td>
              <td class="num" style="font-weight:800">${fmtQty(p.stock)} <span style="font-size:8.5px;color:var(--text-muted)">(${p.stock_src})</span></td>
              <td class="wrap-cell">${escHtml(p.eta)}</td>
              <td class="center">${stBadge}</td>
            </tr>
          `;
        }).join("");
      }
    }

    const tbSol = document.getElementById("tb-rmpm-sol");
    const tfSol = document.getElementById("tf-rmpm-sol");
    if (tbSol && tfSol) {
      let tStk = 0, tRec = 0, tTot = 0;
      if ((rmpm.solean || []).length === 0) {
        tbSol.innerHTML = `<tr><td colspan="6" class="center" style="padding:14px;color:var(--text-muted)">No items in Sheet 4 (Solean_Stock).</td></tr>`;
        tfSol.innerHTML = "";
      } else {
        tbSol.innerHTML = rmpm.solean.map((s: any) => {
          tStk += s.stock_at_solean;
          tRec += s.monthly_receipt;
          tTot += s.total_available;
          return `
            <tr>
              <td style="font-weight:700">${escHtml(s.supplier)}</td>
              <td style="font-weight:800">${escHtml(s.item)}</td>
              <td class="num">${fmtQty(s.stock_at_solean)}</td>
              <td class="num">${fmtQty(s.monthly_receipt)}</td>
              <td class="num" style="font-weight:900;color:var(--blue)">${fmtQty(s.total_available)}</td>
              <td>${escHtml(s.remarks || "--")}</td>
            </tr>
          `;
        }).join("");
        tfSol.innerHTML = `
          <tr>
            <td colspan="2">TOTAL SOLEAN</td>
            <td class="num">${fmtQty(tStk)}</td>
            <td class="num">${fmtQty(tRec)}</td>
            <td class="num">${fmtQty(tTot)}</td>
            <td></td>
          </tr>
        `;
      }
    }

    const tbHy = document.getElementById("tb-rmpm-hy");
    if (tbHy) {
      if ((rmpm.hyundai || []).length === 0) {
        tbHy.innerHTML = `<tr><td colspan="10" class="center" style="padding:14px;color:var(--text-muted)">No items in Sheet 3 (Hyundai_Stock).</td></tr>`;
      } else {
        tbHy.innerHTML = rmpm.hyundai.map((h: any) => {
          const pillCls = h.alert === "Red" ? "red" : (h.alert === "Yellow" ? "amber" : "green");
          const barColor = h.alert === "Red" ? "#dc2626" : (h.alert === "Yellow" ? "#d97706" : "#059669");
          const pctFill = Math.min(100, (h.total_days / 10.0) * 100);
          return `
            <tr>
              <td style="font-weight:800">${escHtml(h.project)}</td>
              <td class="num" style="font-weight:700">${fmtQty(h.hmi_stock)}</td>
              <td class="num" style="font-weight:700">${fmtQty(h.transit_stock)}</td>
              <td class="num" style="font-weight:900">${fmtQty(h.total_stock)}</td>
              <td class="num">${fmtQty(h.daily_req)}</td>
              <td class="num">${h.hmi_days.toFixed(2)} d</td>
              <td class="num">${h.transit_days.toFixed(2)} d</td>
              <td class="num" style="font-weight:900;color:${barColor}">${h.total_days.toFixed(2)} Days</td>
              <td>
                <div class="hy-bar-wrap">
                  <div class="hy-bar-bg">
                    <div style="width:${pctFill}%;height:100%;background:${barColor};"></div>
                  </div>
                </div>
              </td>
              <td class="center"><span class="pill ${pillCls}">${h.alert}</span></td>
            </tr>
          `;
        }).join("");
      }
    }
  }

  function openNew4MModal(key: string, level: string, mf: string, part: string, name: string) {
    const setVal = (id: string, v: string) => {
      const el = document.getElementById(id) as HTMLInputElement | null;
      if (el) el.value = v;
    };
    const titleEl = document.getElementById("modal-4m-title");
    if (titleEl) titleEl.textContent = `Add New 4M Deviation & Escalation — ${mf}`;
    setVal("m-entry-id", "");
    setVal("m-key", key);
    setVal("m-level", level);
    setVal("m-mf", mf);
    setVal("m-part", part);
    setVal("m-name", name);
    setVal("m-4m", "Machine");
    setVal("m-rec", "Yes");
    setVal("m-issues", "");
    setVal("m-action", "");
    setVal("m-resp", "");
    setVal("m-target", "");
    setVal("m-esc", "None");
    setVal("m-status", "Open");
    const delBtn = document.getElementById("btn-del-4m");
    if (delBtn) delBtn.style.display = "none";
    document.getElementById("modal-4m")?.classList.add("open");
  }

  function openEdit4MModal(entryId: string) {
    const existing = DEV_LIST.find(d => d.Entry_ID === entryId);
    if (!existing) return;
    const setVal = (id: string, v: string) => {
      const el = document.getElementById(id) as HTMLInputElement | null;
      if (el) el.value = v;
    };
    const titleEl = document.getElementById("modal-4m-title");
    if (titleEl) titleEl.textContent = `Edit 4M Action & Escalation — ${existing["Mini Factory"]}`;
    setVal("m-entry-id", existing.Entry_ID);
    setVal("m-key", existing.Key);
    setVal("m-level", existing.Level || "MF");
    setVal("m-mf", existing["Mini Factory"] || "");
    setVal("m-part", existing["Product Number"] || "ALL");
    setVal("m-name", existing["Product Name"] || "");
    setVal("m-4m", existing["4M Category"] || "Machine");
    setVal("m-rec", existing["Recoverable"] || "Yes");
    setVal("m-issues", existing["Issues"] || "");
    setVal("m-action", existing["Action Taken"] || "");
    setVal("m-resp", existing["Responsible"] || "");
    setVal("m-target", existing["Target Date"] || "");
    setVal("m-esc", existing["Escalation"] || "None");
    setVal("m-status", existing["Status"] || "Open");
    const delBtn = document.getElementById("btn-del-4m");
    if (delBtn) delBtn.style.display = "inline-block";
    document.getElementById("modal-4m")?.classList.add("open");
  }

  function close4MModal() {
    document.getElementById("modal-4m")?.classList.remove("open");
  }

  async function save4MModal() {
    const getVal = (id: string) => (document.getElementById(id) as HTMLInputElement | null)?.value || "";
    let entryId = getVal("m-entry-id");
    if (!entryId) entryId = "DEV_" + Date.now();
    const payload = {
      Entry_ID: entryId,
      Key: getVal("m-key"),
      Level: getVal("m-level"),
      "Mini Factory": getVal("m-mf"),
      "Product Number": getVal("m-part"),
      "Product Name": getVal("m-name"),
      "4M Category": getVal("m-4m"),
      Recoverable: getVal("m-rec"),
      Issues: getVal("m-issues"),
      "Action Taken": getVal("m-action"),
      Responsible: getVal("m-resp"),
      "Target Date": getVal("m-target"),
      Escalation: getVal("m-esc"),
      Status: getVal("m-status"),
    };

    const idx = DEV_LIST.findIndex(d => d.Entry_ID === entryId);
    if (idx >= 0) DEV_LIST[idx] = payload;
    else DEV_LIST.push(payload);
    renderAll();

    try {
      const res = await fetch("/api/save_4m", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        const j = await res.json();
        if (Array.isArray(j.deviations)) DEV_LIST = j.deviations;
        renderAll();
      }
    } catch {
      localStorage.setItem("EXEC2_4M_LIST_CACHE", JSON.stringify(DEV_LIST));
    }
    close4MModal();
  }

  async function delete4MModal() {
    const entryId = (document.getElementById("m-entry-id") as HTMLInputElement | null)?.value || "";
    if (!entryId) return;
    DEV_LIST = DEV_LIST.filter(d => d.Entry_ID !== entryId);
    renderAll();

    try {
      const res = await fetch("/api/delete_4m", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ Entry_ID: entryId }),
      });
      if (res.ok) {
        const j = await res.json();
        if (Array.isArray(j.deviations)) DEV_LIST = j.deviations;
        renderAll();
      }
    } catch {
      localStorage.setItem("EXEC2_4M_LIST_CACHE", JSON.stringify(DEV_LIST));
    }
    close4MModal();
  }

  function exportTableCSV(tableId: string, filename: string) {
    const tbl = document.getElementById(tableId);
    if (!tbl) return;
    const rows = Array.from(tbl.querySelectorAll("tr"));
    const csv = rows.map(r => {
      const cells = Array.from(r.querySelectorAll("th,td")) as HTMLElement[];
      return cells.map(c => `"${(c.innerText || "").replace(/[⇅▲▼⬇]/g, "").replace(/"/g, '""').trim()}"`).join(",");
    }).join("\n");

    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
  }

  async function runCrmRolloverAndDownload() {
    const btn = document.getElementById("btn-run-crm-rollover");
    if (btn) btn.textContent = "⏳ Generating Workbook...";
    try {
      const res = await fetch("/api/crm/run_rollover", { method: "POST" });
      if (res.ok) {
        await loadAllDataFromServer();
        const a = document.createElement("a");
        a.href = "/api/crm/download_xlsx";
        a.download = "CRM_Weekly_Rollover_Plan.xlsx";
        a.click();
      }
    } catch { /* ignore */ }
    if (btn) btn.textContent = "⚡ Run CRM Rollover & Download XLSX";
  }

  async function openInputFolderModal() {
    document.getElementById("modal-input-folder")?.classList.add("open");
    await refreshInputFolderList();
  }

  function closeInputFolderModal() {
    document.getElementById("modal-input-folder")?.classList.remove("open");
  }

  async function refreshInputFolderList() {
    const box = document.getElementById("input-folder-files-tbody");
    const pathLbl = document.getElementById("input-folder-path-lbl");
    if (!box) return;
    try {
      const res = await fetch("/api/input_files");
      const j = await res.json();
      if (pathLbl && j.folder) pathLbl.textContent = j.folder;
      const files = j.files || [];
      box.innerHTML = files.map((f: any) => {
        const kb = (Number(f.size || 0) / 1024).toFixed(1) + " KB";
        const dt = f.modified ? new Date(f.modified).toLocaleString("en-IN") : "--";
        return `
          <tr>
            <td style="font-weight:800;color:var(--blue)">${escHtml(f.name)}</td>
            <td class="num">${kb}</td>
            <td>${escHtml(dt)}</td>
            <td class="center">
              <a class="btn-xs" style="text-decoration:none;display:inline-block;" href="/api/download_input_file?name=${encodeURIComponent(f.name)}" download>⬇ Download</a>
            </td>
          </tr>
        `;
      }).join("");
    } catch {
      box.innerHTML = `<tr><td colspan="4" class="center">Unable to list Input folder files.</td></tr>`;
    }
  }

  async function uploadFilesToInputFolder() {
    const inp = document.getElementById("inp-upload-files") as HTMLInputElement | null;
    const subf = (document.getElementById("sel-upload-subfolder") as HTMLSelectElement | null)?.value || "";
    const statusEl = document.getElementById("upload-status-msg");
    if (!inp || !inp.files || inp.files.length === 0) return;

    const fd = new FormData();
    fd.append("subfolder", subf);
    Array.from(inp.files).forEach(file => fd.append("files", file));
    if (statusEl) statusEl.textContent = "Uploading & Rebuilding Engine...";

    try {
      const res = await fetch("/api/upload_input_files", {
        method: "POST",
        body: fd,
      });
      if (res.ok) {
        inp.value = "";
        await refreshInputFolderList();
        await loadAllDataFromServer();
        if (statusEl) statusEl.textContent = "✔ Uploaded to /Input and refreshed all views!";
      } else {
        if (statusEl) statusEl.textContent = "Upload failed.";
      }
    } catch {
      if (statusEl) statusEl.textContent = "Upload error.";
    }
  }

  async function loadAllDataFromServer() {
    const res = await fetch("/api/data");
    DATA = await res.json();
    DEV_LIST = Array.isArray(DATA.deviations) ? [...DATA.deviations] : [];
    CALLOUT_NOTES = Array.isArray(DATA.callouts) ? [...DATA.callouts] : [];
    MANPOWER_ACTIONS = DATA.manpower_actions || {};
    populateDropdowns();
    renderAll();
  }

  Object.assign(window, {
    onTopDateChange,
    onFilterChange,
    downloadActiveSnapshot,
    downloadMDSnapshotImage,
    downloadDailyExecSnapshotImage,
    toggleKPIRibbon,
    drillDownAction,
    drillUpAction,
    drillToMiniFactory,
    collapseExpandAllPanels,
    togglePanel,
    toggleRedHighlighter,
    toggleTheme,
    resetFilters,
    switchTab,
    switchRMPMSubtab,
    setGraphSeries,
    setGraphUnit,
    drawProductionComboChart,
    renderAll,
    openTablePopout,
    closeTablePopout,
    openDateMaterialPopout,
    openMFProductPopout,
    onPopoutScopeFilterChange,
    setPopoutUnit,
    filterPopoutTable,
    exportTableCSV,
    setPartStatusFilter,
    rmpmDrillDown,
    rmpmDrillUp,
    setRMPMWeek,
    renderRMPMSchedule,
    renderCRMTab,
    setDEUUnit,
    setDEUViewMode,
    onMPYearChange,
    renderManpowerTab,
    setMPDisplayMode,
    setMPGraphVisible,
    setMPWatchlistMode,
    saveManpowerEmpAction,
    toggleCalloutDrawer,
    addDashboardCallout,
    removeDashboardCallout,
    openNew4MModal,
    openEdit4MModal,
    close4MModal,
    save4MModal,
    delete4MModal,
    setSort,
    selectDateFromChart,
    runCrmRolloverAndDownload,
    openInputFolderModal,
    closeInputFolderModal,
    uploadFilesToInputFolder,
    refreshInputFolderList,
  });

  document.addEventListener("click", (e: any) => {
    if (!STATE.redHighlighter) return;
    const tr = e.target.closest("tbody tr");
    if (tr && !e.target.closest("button") && !e.target.closest("input")) {
      tr.classList.toggle("hl-red-row");
    }
  });

  document.addEventListener("keydown", (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      closeTablePopout();
      close4MModal();
      closeInputFolderModal();
    }
  });

  window.addEventListener("resize", () => {
    drawProductionComboChart();
    renderDailyExecutiveUpdate();
    renderManpowerTab();
  });

  await loadAllDataFromServer();
}
