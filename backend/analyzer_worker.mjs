// Persistent Node.js worker wrapping LeoBlackMT/osumania_map_analyser's full pipeline.
// Communicates via newline-delimited JSON on stdin/stdout so difficulty + pattern + MSD
// analysis runs off the game/UI thread with an in-memory LRU cache.

import fs from "node:fs/promises";
import readline from "node:readline";
import { runAnalysisPipeline } from "../vendor/mma/pipeline/runAnalysisPipeline.js";
import { classifyCompanellaDifficulty } from "../vendor/mma/estimator/companellaEstimator.js";
import { applyCompanellaToMixedResult } from "../vendor/mma/estimator/mixedEstimator.js";
import { numericToRcLabel, rcLabelToNumeric } from "../vendor/mma/estimator/rcDifficultyFormat.js";
import { detectVibro, detectVibroFromLongjackPattern, detectVibroFromMetadata } from "../vendor/mma/patterns/chartVibro.js";
import { APP_CONFIG } from "../vendor/config.js";

const GREEK_TABLE = [
    { base: 11, name: "Alpha", full: "Alpha", lower: "α", upper: "Α" },
    { base: 12, name: "Beta", full: "Beta", lower: "β", upper: "Β" },
    { base: 13, name: "Gamma", full: "Gamma", lower: "γ", upper: "Γ" },
    { base: 14, name: "Delta", full: "Delta", lower: "δ", upper: "Δ" },
    { base: 15, name: "Epsilon", full: "Epsilon", lower: "ε", upper: "Ε" },
    { base: 16, name: "Zeta", full: "Emik Zeta", lower: "ζ", upper: "Ζ" },
    { base: 17, name: "Eta", full: "Thaumiel Eta", lower: "η", upper: "Η" },
    { base: 18, name: "Theta", full: "CloverWisp Theta", lower: "θ", upper: "Θ" },
    { base: 19, name: "Iota", full: "Iota", lower: "ι", upper: "Ι" },
    { base: 20, name: "Kappa", full: "Kappa", lower: "κ", upper: "Κ" },
];

const SKILLSET_META = {
    jack: { key: "jack", zh: "叠", en: "Jack", fullEn: "Jack" },
    chord: { key: "chord", zh: "切", en: "Stream", fullEn: "Stream" },
    tech: { key: "tech", zh: "技", en: "Tech", fullEn: "Technical" },
    stream: { key: "stream", zh: "乱", en: "Speed", fullEn: "Speed" },
    ln: { key: "ln", zh: "面", en: "LN", fullEn: "Long Note" },
    vibro: { key: "vibro", zh: "震", en: "Vibro", fullEn: "Vibro" },
};

const LRU_MAX = 240;
const singleRunCache = new Map();

function lruGet(key) {
    if (!singleRunCache.has(key)) return null;
    const val = singleRunCache.get(key);
    singleRunCache.delete(key);
    singleRunCache.set(key, val);
    return val;
}

function lruSet(key, val) {
    if (singleRunCache.has(key)) singleRunCache.delete(key);
    singleRunCache.set(key, val);
    if (singleRunCache.size > LRU_MAX) {
        const oldest = singleRunCache.keys().next().value;
        singleRunCache.delete(oldest);
    }
}

function parseTierOffset(text) {
    const s = String(text || "").toLowerCase();
    if (/\bmid\s*[/-]\s*high\b|\bmidhigh\b/.test(s)) return { tier: "mid/high", shortTier: "+", offset: 0.2 };
    if (/\bmid\s*[/-]\s*low\b|\bmidlow\b/.test(s)) return { tier: "mid/low", shortTier: "-", offset: -0.2 };
    if (/\bhigh\b/.test(s)) return { tier: "high", shortTier: "++", offset: 0.4 };
    if (/\blow\b/.test(s)) return { tier: "low", shortTier: "--", offset: -0.4 };
    if (/\bmid\b/.test(s)) return { tier: "mid", shortTier: "", offset: 0.0 };
    return { tier: "mid", shortTier: "", offset: 0.0 };
}

const SEVEN_K_SPECIAL = {
    gamma: { base: 11, symbol: "Gamma", danName: "Regular Gamma" },
    azimuth: { base: 12, symbol: "Azimuth", danName: "Regular Azimuth" },
    zenith: { base: 13, symbol: "Zenith", danName: "Regular Zenith" },
    stellium: { base: 14, symbol: "Stellium", danName: "Regular Stellium" },
};

export function parseLnLabel(lnRawLabel) {
    const clean = String(lnRawLabel || "").trim();
    if (!clean) return null;
    const isBelow = clean.startsWith("<");
    const isAbove = clean.startsWith(">");
    const stripped = clean.replace(/^[<>]\s*/, "").trim();

    // 7K named LN tiers: "LN Gamma mid", "LN Azimuth high", "LN Zenith low", "LN Stellium mid"
    const named7k = stripped.match(/^LN\s+(Gamma|Azimuth|Zenith|Stellium)(?:\s+(.+))?$/i);
    if (named7k) {
        const key = named7k[1].toLowerCase();
        const spec = SEVEN_K_SPECIAL[key];
        const tierInfo = parseTierOffset(named7k[2] || "");
        let numeric = spec.base + tierInfo.offset;
        if (isBelow) numeric -= 0.25;
        if (isAbove) numeric += 0.25;
        const boundPrefix = isBelow ? "< " : (isAbove ? "> " : "");
        return {
            family: "ln",
            rawLabel: clean,
            numeric: Number(numeric.toFixed(2)),
            base: spec.base,
            symbol: `${boundPrefix}LN ${spec.symbol}`,
            tier: tierInfo.tier,
            shortTier: tierInfo.shortTier,
            titlePrefix: null,
            isOutOfBounds: isBelow || isAbove,
        };
    }

    const match = stripped.match(/^(?:(Hypersovae|Lnlism)\s+)?LN\s*(-?\d+(?:\.\d+)?)(?:\s+(.+))?$/i);
    if (!match) {
        return {
            family: "ln",
            rawLabel: clean,
            numeric: null,
            base: null,
            symbol: clean,
            tier: "",
            shortTier: "",
            titlePrefix: null,
            isOutOfBounds: isBelow || isAbove,
        };
    }
    const titlePrefix = match[1] || null;
    const base = Number(match[2]);
    const tierInfo = parseTierOffset(match[3] || "");
    let numeric = base + tierInfo.offset;
    if (isBelow) numeric -= 0.25;
    if (isAbove) numeric += 0.25;
    const boundPrefix = isBelow ? "< " : (isAbove ? "> " : "");
    return {
        family: "ln",
        rawLabel: clean,
        numeric: Number(numeric.toFixed(2)),
        base,
        symbol: `${boundPrefix}LN ${base}`,
        tier: tierInfo.tier,
        shortTier: tierInfo.shortTier,
        titlePrefix,
        isOutOfBounds: isBelow || isAbove,
    };
}

export function parseRcDifficulty(rcRawLabel, explicitNumeric) {
    const clean = String(rcRawLabel || "").split("||")[0].trim();
    const isBelow = clean.startsWith("<");
    const isAbove = clean.startsWith(">");
    const stripped = clean.replace(/^[<>]\s*/, "").trim();
    const boundPrefix = isBelow ? "< " : (isAbove ? "> " : "");

    // 7K Regular named tiers: "Regular Azimuth mid", "Regular Zenith high", "Regular Stellium low"
    const reg7k = stripped.match(/^Regular\s+(Azimuth|Zenith|Stellium|Gamma)(?:\s+(.+))?$/i);
    if (reg7k) {
        const key = reg7k[1].toLowerCase();
        const spec = SEVEN_K_SPECIAL[key];
        const tierInfo = parseTierOffset(reg7k[2] || "");
        let numeric = explicitNumeric !== null && explicitNumeric !== undefined && Number.isFinite(Number(explicitNumeric))
            ? Number(explicitNumeric)
            : spec.base + tierInfo.offset;
        if (isBelow) numeric -= 0.25;
        if (isAbove) numeric += 0.25;
        return {
            family: "rc",
            rawLabel: clean,
            numeric: Number(numeric.toFixed(2)),
            base: spec.base,
            symbol: `${boundPrefix}${spec.symbol}`,
            greekLower: key === "gamma" ? "γ" : null,
            greekUpper: key === "gamma" ? "Γ" : null,
            danName: spec.danName,
            shortName: spec.symbol,
            tier: tierInfo.tier,
            shortTier: tierInfo.shortTier,
            isOutOfBounds: isBelow || isAbove,
        };
    }

    let numeric = explicitNumeric !== null && explicitNumeric !== undefined && Number.isFinite(Number(explicitNumeric))
        ? Number(explicitNumeric)
        : rcLabelToNumeric(clean);
    if (numeric == null && (isBelow || isAbove)) {
        const inner = rcLabelToNumeric(stripped);
        if (inner != null) {
            numeric = inner + (isBelow ? -0.25 : 0.25);
        }
    }

    if (!Number.isFinite(numeric)) {
        return {
            family: "rc",
            rawLabel: clean || "Unknown",
            numeric: null,
            base: null,
            symbol: clean || "?",
            greekLower: null,
            greekUpper: null,
            danName: clean || "Unknown",
            tier: "",
            shortTier: "",
            isOutOfBounds: isBelow || isAbove,
        };
    }

    const derivedLabel = clean && !/^invalid/i.test(clean) ? clean : numericToRcLabel(numeric);
    const roundedBase = Math.max(-2, Math.min(20, Math.round(numeric)));
    const tierInfo = parseTierOffset(derivedLabel);

    if (roundedBase >= 11) {
        const g = GREEK_TABLE[Math.min(GREEK_TABLE.length - 1, roundedBase - 11)];
        return {
            family: "rc",
            rawLabel: derivedLabel,
            numeric: Number(numeric.toFixed(2)),
            base: roundedBase,
            symbol: `${boundPrefix}${g.lower}`,
            greekLower: g.lower,
            greekUpper: g.upper,
            danName: g.full,
            shortName: g.name,
            tier: tierInfo.tier,
            shortTier: tierInfo.shortTier,
            isOutOfBounds: isBelow || isAbove,
        };
    }
    if (roundedBase >= 1) {
        return {
            family: "rc",
            rawLabel: derivedLabel,
            numeric: Number(numeric.toFixed(2)),
            base: roundedBase,
            symbol: `${boundPrefix}Rf.${roundedBase}`,
            greekLower: null,
            greekUpper: null,
            danName: `Reform ${roundedBase}`,
            shortName: `Rf.${roundedBase}`,
            tier: tierInfo.tier,
            shortTier: tierInfo.shortTier,
            isOutOfBounds: isBelow || isAbove,
        };
    }
    const introNum = Math.max(1, Math.min(3, roundedBase + 3));
    return {
        family: "rc",
        rawLabel: derivedLabel,
        numeric: Number(numeric.toFixed(2)),
        base: roundedBase,
        symbol: `${boundPrefix}In.${introNum}`,
        greekLower: null,
        greekUpper: null,
        danName: `Intro ${introNum}`,
        shortName: `In.${introNum}`,
        tier: tierInfo.tier,
        shortTier: tierInfo.shortTier,
        isOutOfBounds: isBelow || isAbove,
    };
}

/**
 * Classify map into one of the 5 user-defined skillsets:
 *   - jack   (叠: Jack / Chordjack / Speedjack / Longjack / Minijack)
 *   - chord  (切: Jumpstream / Handstream / Chordstream / Jumptrill / Split Trill)
 *   - tech   (技: Technical / Mixed anti-flow / Hybrid)
 *   - stream (乱: Stream / Trills / Rolls / High-speed single-note stairs)
 *   - ln     (面: Long Note / HB / Coordination / Density / Wildcard)
 */
export function classifyFiveSkillset(patternReport, ettValues, lnRatioInput) {
    const lnRatio = Number.isFinite(Number(patternReport?.LNPercent))
        ? Number(patternReport.LNPercent)
        : (Number(lnRatioInput) || 0);
    const hbRatio = Number(patternReport?.HBRowRatio) || 0;
    const modeTag = String(patternReport?.ModeTag || (lnRatio >= 0.9 ? "LN" : (lnRatio <= 0.15 ? "RC" : "Mix")));
    const category = String(patternReport?.Category || "Uncategorised");
    const clusters = Array.isArray(patternReport?.Clusters) ? patternReport.Clusters : [];

    let jackImp = 0;
    let chordImp = 0;
    let streamImp = 0;
    let lnImp = 0;
    let mixedImp = 0;

    for (const c of clusters) {
        const amt = Number(c?.Amount) || 0;
        const mult = Number(c?.RatingMultiplier) || 1;
        const bpm = Math.max(30, Number(c?.BPM) || 120);
        const imp = amt * mult * bpm;
        const pat = String(c?.Pattern || "");
        if (c?.Mixed) mixedImp += imp;
        if (pat === "Jacks") {
            jackImp += imp;
        } else if (pat === "Chordstream") {
            chordImp += imp;
        } else if (pat === "Stream") {
            streamImp += imp;
        } else if (pat === "Coordination" || pat === "Density" || pat === "Wildcard") {
            lnImp += imp;
        }
    }

    const totalRcImp = jackImp + chordImp + streamImp;
    const totalAllImp = totalRcImp + lnImp;

    const msd = ettValues && typeof ettValues === "object" ? ettValues : {};
    const mStream = Number(msd.Stream) || 0;
    const mJs = Number(msd.Jumpstream) || 0;
    const mHs = Number(msd.Handstream) || 0;
    const mJackSpd = Number(msd.JackSpeed) || 0;
    const mChordjack = Number(msd.Chordjack) || 0;
    const mTech = Number(msd.Technical) || 0;

    const mJackPeak = Math.max(mChordjack, mJackSpd * 0.96);
    const mChordPeak = Math.max(mJs, mHs);
    const topNonTechMsd = Math.max(mStream, mChordPeak, mJackPeak, 1e-6);

    const catLower = category.toLowerCase();
    const hasTechSuffix = /\btech\b/i.test(category);
    const pureJackShare = totalRcImp > 0 ? jackImp / totalRcImp : 0;
    const pureStreamShare = totalRcImp > 0 ? streamImp / totalRcImp : 0;
    const mixedShare = totalRcImp > 0 ? mixedImp / totalRcImp : 0;

    // Determine the underlying RC skillset (叠/切/技/乱) even for LN maps so LN maps
    // can also credit their Regular (RC) difficulty into the matching RC skillset.
    const isStrongMsdTech = mTech > 5
        && mTech >= topNonTechMsd * 1.01
        && pureJackShare < 0.68
        && pureStreamShare < 0.72;
    const isInterludeTech = hasTechSuffix && pureJackShare < 0.72 && (mixedShare >= 0.35 || mTech >= topNonTechMsd * 0.94);
    const isCatJack = /jack|quadstream|glut/i.test(catLower);
    const isCatChord = /jumpstream|handstream|chordstream|jumptrill|split trill|bracket|double stream|chord roll/i.test(catLower);

    let rcResult;
    if (isInterludeTech || isStrongMsdTech) {
        rcResult = {
            skillset: "tech",
            ...SKILLSET_META.tech,
            subCategory: category,
            modeTag,
            lnRatio,
            confidence: 0.85,
        };
    } else if (
        isCatJack
        || (totalRcImp > 0 && jackImp >= chordImp && jackImp >= streamImp && jackImp > 0)
        || (mJackPeak > 5 && mJackPeak >= Math.max(mChordPeak, mStream) * 1.03 && pureJackShare >= 0.22)
    ) {
        rcResult = {
            skillset: "jack",
            ...SKILLSET_META.jack,
            subCategory: category,
            modeTag,
            lnRatio,
            confidence: Number((totalRcImp > 0 ? Math.max(0.55, pureJackShare) : 0.75).toFixed(2)),
        };
    } else if (
        isCatChord
        || (totalRcImp > 0 && chordImp >= streamImp && chordImp > 0)
        || (totalRcImp === 0 && mChordPeak >= mStream)
    ) {
        rcResult = {
            skillset: "chord",
            ...SKILLSET_META.chord,
            subCategory: category,
            modeTag,
            lnRatio,
            confidence: Number((totalRcImp > 0 ? Math.max(0.55, chordImp / totalRcImp) : 0.7).toFixed(2)),
        };
    } else {
        rcResult = {
            skillset: "stream",
            ...SKILLSET_META.stream,
            subCategory: category,
            modeTag,
            lnRatio,
            confidence: Number((totalRcImp > 0 ? Math.max(0.55, pureStreamShare) : 0.7).toFixed(2)),
        };
    }

    // 1. 面 (LN): pure LN, HB (>=10% hybrid hold rows with >15% LN), >=32% LN ratio,
    // or LN patterns dominate the chart.
    if (
        modeTag === "LN"
        || modeTag === "HB"
        || lnRatio >= 0.32
        || (lnRatio >= 0.18 && totalAllImp > 0 && lnImp >= totalRcImp * 0.85)
    ) {
        return {
            skillset: "ln",
            rcSkillset: rcResult.skillset,
            ...SKILLSET_META.ln,
            subCategory: category !== "Uncategorised" ? category : modeTag,
            modeTag,
            lnRatio,
            confidence: Number(Math.min(1, Math.max(lnRatio, totalAllImp > 0 ? lnImp / totalAllImp : 0.6)).toFixed(2)),
        };
    }

    return {
        ...rcResult,
        rcSkillset: rcResult.skillset,
    };
}

function downsampleGraph(graph, targetPoints = 120) {
    if (!graph) return [];
    let rawArr = null;
    if (Array.isArray(graph)) {
        rawArr = graph;
    } else if (typeof graph === "object" && (Array.isArray(graph.values) || ArrayBuffer.isView(graph.values))) {
        rawArr = Array.from(graph.values);
    }
    if (!rawArr || rawArr.length === 0) return [];

    const values = rawArr.map((pt) => {
        if (typeof pt === "number") return Number.isFinite(pt) && pt >= 0 ? pt : 0;
        if (Array.isArray(pt)) return Number.isFinite(Number(pt[1])) ? Math.max(0, Number(pt[1])) : 0;
        if (pt && typeof pt === "object") {
            const v = Number(pt.star ?? pt.value ?? pt.y ?? 0);
            return Number.isFinite(v) && v >= 0 ? v : 0;
        }
        return 0;
    });
    if (values.length <= targetPoints) {
        return values.map((v) => Number(v.toFixed(3)));
    }
    const out = [];
    const bucketSize = values.length / targetPoints;
    for (let i = 0; i < targetPoints; i += 1) {
        const start = Math.floor(i * bucketSize);
        const end = Math.max(start + 1, Math.floor((i + 1) * bucketSize));
        let sum = 0;
        let peak = 0;
        for (let j = start; j < end && j < values.length; j += 1) {
            sum += values[j];
            if (values[j] > peak) peak = values[j];
        }
        const mean = sum / (end - start);
        out.push(Number((0.65 * mean + 0.35 * peak).toFixed(3)));
    }
    return out;
}

async function runSingleRateAnalysis(rawText, cacheKeyPrefix, {
    estimatorAlgorithm = "Mixed",
    speedRate = 1.0,
    odFlag = null,
    cvtFlag = null,
    classicMod = false,
    withGraph = true,
    withPattern = true,
} = {}) {
    const rateNorm = Number(speedRate) > 0 ? Number(Number(speedRate).toFixed(4)) : 1.0;
    const singleKey = `${cacheKeyPrefix}|${estimatorAlgorithm}|${rateNorm}|${odFlag ?? "none"}|${cvtFlag ?? "none"}|${classicMod ? 1 : 0}`;
    const hit = lruGet(singleKey);
    if (hit) return hit;

    const pipelineOptions = {
        speedRate: rateNorm,
        odFlag: odFlag || null,
        cvtFlag: cvtFlag || null,
        classicMod: Boolean(classicMod),
        withGraph: Boolean(withGraph),
        withPpMetrics: true,
        forceSunnyReferenceHo: true,
        forceSunnyWindow: true,
        enableAnalyzeLN: true,
        enableAlwaysShowLNDifficulty: false,
        display6kLevel: true,
        extendedEstimationRange: false,
        withPattern: Boolean(withPattern),
        withEtterna: true,
        withInterlude: true,
        etternaVersion: "0.72.3",
        companellaEtternaVersion: "0.74.0",
    };

    const res = await runAnalysisPipeline({
        rawText,
        estimatorAlgorithm,
        options: pipelineOptions,
    });

    let rework = { ...(res.rework || {}) };
    if (!rework.graph && res.sunnyWindow?.graph) {
        rework.graph = res.sunnyWindow.graph;
    }
    let actualAlgorithm = res.actualEstimatorAlgorithm || estimatorAlgorithm;

    // Apply SunnyWindow LN half override (matching MMA analysis.js:764-776)
    if (res.sunnyWindow && typeof res.sunnyWindow.estDiff === "string") {
        const swParts = res.sunnyWindow.estDiff.split("||").map((s) => s.trim()).filter(Boolean);
        const rwParts = String(rework.estDiff || "").split("||").map((s) => s.trim()).filter(Boolean);
        const lnRatio = Number(rework.lnRatio ?? res.parsedSummary?.lnRatio ?? 0);
        if (swParts.length >= 2 && lnRatio >= 0.15 && !/^unsupported/i.test(String(rework.estDiff || ""))) {
            const newLnHalf = swParts[swParts.length - 1];
            rework.estDiff = `${rwParts[0] || swParts[0]} || ${newLnHalf}`;
            if (rework.mixedCompanellaPlan) {
                rework.mixedCompanellaPlan = {
                    ...rework.mixedCompanellaPlan,
                    lnDifficulty: newLnHalf,
                };
            }
        }
    }

    // Apply Companella ONNX inference when Mixed left a plan or Companella was directly chosen
    const colCount = Number(rework.columnCount || res.parsedSummary?.columnCount || 4);
    const shouldRunCompanella = colCount === 4
        && (estimatorAlgorithm === "Companella" || rework.mixedCompanellaPlan != null);
    if (shouldRunCompanella) {
        try {
            const msdSource = res.companellaEttResult?.values || res.ettResult?.values;
            if (msdSource && Number.isFinite(res.interludeStar) && Number.isFinite(rework.star)) {
                const compRes = await classifyCompanellaDifficulty({
                    msdValues: msdSource,
                    interludeStar: res.interludeStar,
                    sunnyStar: rework.star,
                });
                if (estimatorAlgorithm === "Companella") {
                    rework.estDiff = compRes.estDiff;
                    rework.numericDifficulty = compRes.numericDifficulty;
                    actualAlgorithm = "Companella";
                } else if (rework.mixedCompanellaPlan) {
                    const merged = applyCompanellaToMixedResult(rework, compRes);
                    rework = merged;
                    if (merged.companellaCapsule) {
                        actualAlgorithm = merged.companellaCapsule;
                    } else if (merged.actualEstimatorAlgorithm) {
                        actualAlgorithm = merged.actualEstimatorAlgorithm;
                    }
                }
            }
        } catch (_err) {
            // Soft fallback to baseline on ONNX failure, identical to MMA analysis.js
        }
    }

    // Vibro detection (aligned with ManiaMapAnalysis / MML 3-way detector)
    let isVibro = detectVibroFromMetadata(res.parsedSummary?.metadata || {});
    if (!isVibro && res.vibro?.eligible && res.ettResult?.values) {
        isVibro = detectVibro(
            res.ettResult.values,
            APP_CONFIG.etterna.vibroJackspeedRatioThreshold,
        );
    }
    if (!isVibro && res.patternReport) {
        isVibro = detectVibroFromLongjackPattern(res.patternReport, 0.55, 180);
    }

    const estParts = String(rework.estDiff || "").split("||").map((s) => s.trim()).filter(Boolean);
    const rcHalfLabel = estParts[0] || "Unknown";
    const lnHalfLabel = estParts.length > 1
        ? estParts[estParts.length - 1]
        : (res.sunnyWindow?.estDiff?.includes("||")
            ? res.sunnyWindow.estDiff.split("||").pop().trim()
            : null);

    const rcParsed = parseRcDifficulty(rcHalfLabel, rework.numericDifficulty);
    const lnParsed = lnHalfLabel ? parseLnLabel(lnHalfLabel) : null;

    const output = {
        rate: rateNorm,
        star: Number.isFinite(Number(rework.star)) ? Number(Number(rework.star).toFixed(2)) : 0,
        lnStar: Number.isFinite(Number(res.sunnyWindow?.lnStar)) ? Number(Number(res.sunnyWindow.lnStar).toFixed(2)) : null,
        interludeStar: Number.isFinite(Number(res.interludeStar)) ? Number(Number(res.interludeStar).toFixed(2)) : null,
        sixKConst: res.sixKConst,
        estDiff: isVibro ? `VIBRO (${rcHalfLabel})` : String(rework.estDiff || "Unknown"),
        numericDifficulty: rcParsed.numeric,
        actualAlgorithm,
        isVibro,
        rcDifficulty: rcParsed,
        lnDifficulty: lnParsed,
        lnRatio: Number((Number(rework.lnRatio ?? res.parsedSummary?.lnRatio ?? 0)).toFixed(4)),
        columnCount: colCount,
        od: Number.isFinite(Number(res.parsedSummary?.od)) ? Number(res.parsedSummary.od) : 8,
        totalNotes: Number(res.ppMetrics?.totalNotes) || 0,
        metadata: res.parsedSummary?.metadata || {},
        patternReport: res.patternReport || null,
        topClusters: (res.patternTopFiveClusters || []).slice(0, 5),
        msd: res.ettResult?.values || null,
        graph: withGraph ? downsampleGraph(rework.graph, 120) : [],
    };

    lruSet(singleKey, output);
    return output;
}

export async function analyzeBeatmapDual({
    osuPath,
    rawText: providedText = null,
    md5 = "",
    estimatorAlgorithm = "Mixed",
    speedRate = 1.0,
    odFlag = null,
    cvtFlag = null,
    classicMod = false,
} = {}) {
    const rawText = providedText != null ? String(providedText) : await fs.readFile(osuPath, "utf8");
    if (!rawText.includes("[HitObjects]")) {
        throw new Error("Empty beatmap (no HitObjects section)");
    }
    const cachePrefix = md5 || `${osuPath || "mem"}:${rawText.length}`;
    const rateNorm = Number(speedRate) > 0 ? Number(Number(speedRate).toFixed(4)) : 1.0;

    // 1. Base rate (1.00x, same classicMod so 1.0x NM base === current identically!)
    const isUnmoddedRate = Math.abs(rateNorm - 1.0) < 1e-4 && !odFlag && !cvtFlag;
    const base = await runSingleRateAnalysis(rawText, cachePrefix, {
        estimatorAlgorithm,
        speedRate: 1.0,
        odFlag: null,
        cvtFlag: null,
        classicMod: Boolean(classicMod),
        withGraph: isUnmoddedRate,
        withPattern: true,
    });

    // 2. Current modded rate (reuse base if identical!)
    const current = isUnmoddedRate
        ? base
        : await runSingleRateAnalysis(rawText, cachePrefix, {
            estimatorAlgorithm,
            speedRate: rateNorm,
            odFlag,
            cvtFlag,
            classicMod: Boolean(classicMod),
            withGraph: true,
            withPattern: Boolean(cvtFlag), // pattern only changes if IN/HO converts notes
        });

    const activePatternReport = current.patternReport || base.patternReport;
    const activeMsd = current.msd || base.msd;
    const baseClassification = classifyFiveSkillset(activePatternReport, activeMsd, current.lnRatio);
    const classification = current.isVibro
        ? {
            skillset: "vibro",
            rcSkillset: "vibro",
            ...SKILLSET_META.vibro,
            subCategory: baseClassification.subCategory || "Vibro",
            modeTag: baseClassification.modeTag || "RC",
            lnRatio: current.lnRatio,
            confidence: 0.95,
        }
        : baseClassification;

    // Pick primary difficulty object matching the chart's skillset (LN vs RC)
    const pickPrimaryDiff = (rateObj) => {
        if (classification.skillset === "ln") {
            if (rateObj.lnDifficulty && rateObj.lnDifficulty.numeric != null) {
                return rateObj.lnDifficulty;
            }
            if (rateObj.lnDifficulty) {
                return rateObj.lnDifficulty;
            }
        }
        return rateObj.rcDifficulty;
    };

    const basePrimary = pickPrimaryDiff(base);
    const currentPrimary = pickPrimaryDiff(current);

    const formatSkillBadge = (diffObj) => {
        if (!diffObj) return `${classification.en} ?`;
        if (classification.skillset === "ln") {
            return diffObj.symbol || "LN ?";
        }
        return `${classification.en} ${diffObj.symbol || "?"}`;
    };

    return {
        md5,
        columnCount: current.columnCount,
        od: current.od,
        totalNotes: current.totalNotes || base.totalNotes,
        lnRatio: current.lnRatio,
        isVibro: current.isVibro,
        skillset: classification.skillset,
        rcSkillset: classification.rcSkillset || classification.skillset,
        skillsetZh: classification.zh,
        skillsetEn: classification.en,
        skillsetFullEn: classification.fullEn,
        subCategory: classification.subCategory,
        modeTag: classification.modeTag,
        confidence: classification.confidence,
        base: {
            rate: 1.0,
            star: base.star,
            lnStar: base.lnStar,
            estDiff: base.estDiff,
            actualAlgorithm: base.actualAlgorithm,
            primary: basePrimary,
            rc: base.rcDifficulty,
            ln: base.lnDifficulty,
            badge: formatSkillBadge(basePrimary),
            msdOverall: base.msd?.Overall ? Number(base.msd.Overall.toFixed(2)) : null,
        },
        current: {
            rate: current.rate,
            star: current.star,
            lnStar: current.lnStar,
            estDiff: current.estDiff,
            actualAlgorithm: current.actualAlgorithm,
            primary: currentPrimary,
            rc: current.rcDifficulty,
            ln: current.lnDifficulty,
            badge: formatSkillBadge(currentPrimary),
            msd: current.msd,
            msdOverall: current.msd?.Overall ? Number(current.msd.Overall.toFixed(2)) : null,
            graph: current.graph?.length ? current.graph : base.graph,
        },
        topClusters: (activePatternReport?.Clusters || base.topClusters || []).slice(0, 5).map((c) => ({
            pattern: c.Pattern,
            subtype: c.SpecificTypes?.[0]?.[0] || c.Pattern,
            bpm: c.BPM ? Math.round(c.BPM * current.rate) : null,
            baseBpm: c.BPM ? Math.round(c.BPM) : null,
            amount: c.Amount ? Number(c.Amount.toFixed(2)) : 0,
            mixed: Boolean(c.Mixed),
        })),
    };
}

// CLI / persistent JSONL worker mode
if (import.meta.url.endsWith("analyzer_worker.mjs") && process.argv[1]?.endsWith("analyzer_worker.mjs")) {
    const rl = readline.createInterface({
        input: process.stdin,
        crlfDelay: Infinity,
    });

    process.stdout.write(JSON.stringify({ type: "ready", pid: process.pid }) + "\n");

    rl.on("line", async (line) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        let req;
        try {
            req = JSON.parse(trimmed);
        } catch (err) {
            process.stdout.write(JSON.stringify({ id: null, ok: false, error: "Invalid JSON" }) + "\n");
            return;
        }
        const id = req.id ?? null;
        if (req.cmd === "ping") {
            process.stdout.write(JSON.stringify({ id, ok: true, pong: true }) + "\n");
            return;
        }
        try {
            const data = await analyzeBeatmapDual(req.payload || req);
            process.stdout.write(JSON.stringify({ id, ok: true, data }) + "\n");
        } catch (err) {
            process.stdout.write(JSON.stringify({
                id,
                ok: false,
                error: String(err?.message || err),
            }) + "\n");
        }
    });
}
