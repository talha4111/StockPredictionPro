"""
StockPredictionPro — Türkiye Yurt Dışı Hisse Vergi Motoru (GVK Mükerrer Md. 80 & 81)
===================================================================================
- Resmi TÜİK Yİ-ÜFE (2003=100) aylık endeks serisi (2021-01 → 2026-11).
- İsteğe bağlı `web/data/yi_ufe_override.json` ile yeni açıklanan aylar kod değiştirmeden eklenebilir.
- Alıştan bir önceki ay ile satıştan bir önceki ay arasındaki Yİ-ÜFE artışı >= %10 ise
  maliyet endekslemesi otomatik uygulanır (enflasyon kaynaklı sahte TL kârı vergilendirilmez).
- Alış ve satış komisyonları (TL karşılıkları) yasal gider olarak matrahtan düşülür.
- GVK Madde 103 artan oranlı gelir vergisi tarifesiyle (%15–%40) tahmini vergi yükü hesaplanır.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_OVERRIDE_PATH = os.path.join(_PROJECT_ROOT, "web", "data", "yi_ufe_override.json")

# Resmi TÜİK Yİ-ÜFE (2003=100) aylık endeks tablosu
TUIK_YI_UFE: dict[str, float] = {
    # 2021
    "2021-01": 583.38, "2021-02": 590.52, "2021-03": 614.93, "2021-04": 641.63,
    "2021-05": 666.79, "2021-06": 693.54, "2021-07": 710.61, "2021-08": 730.28,
    "2021-09": 741.58, "2021-10": 780.45, "2021-11": 858.43, "2021-12": 1022.25,
    # 2022
    "2022-01": 1129.03, "2022-02": 1210.60, "2022-03": 1321.90, "2022-04": 1423.27,
    "2022-05": 1548.01, "2022-06": 1652.75, "2022-07": 1738.21, "2022-08": 1780.05,
    "2022-09": 1865.09, "2022-10": 2011.13, "2022-11": 2026.08, "2022-12": 2021.19,
    # 2023
    "2023-01": 2105.17, "2023-02": 2138.04, "2023-03": 2147.44, "2023-04": 2164.94,
    "2023-05": 2179.02, "2023-06": 2320.72, "2023-07": 2511.75, "2023-08": 2659.60,
    "2023-09": 2749.98, "2023-10": 2803.29, "2023-11": 2882.04, "2023-12": 2915.02,
    # 2024
    "2024-01": 3035.59, "2024-02": 3149.03, "2024-03": 3252.79, "2024-04": 3369.98,
    "2024-05": 3435.96, "2024-06": 3483.25, "2024-07": 3550.88, "2024-08": 3610.51,
    "2024-09": 3659.84, "2024-10": 3707.10, "2024-11": 3731.43, "2024-12": 3746.52,
    # 2025
    "2025-01": 3861.33, "2025-02": 3943.01, "2025-03": 4017.30, "2025-04": 4128.19,
    "2025-05": 4230.69, "2025-06": 4334.94, "2025-07": 4409.73, "2025-08": 4518.89,
    "2025-09": 4632.89, "2025-10": 4708.20, "2025-11": 4747.63, "2025-12": 4783.04,
    # 2026
    "2026-01": 4910.53, "2026-02": 5029.76, "2026-03": 5145.36, "2026-04": 5308.46,
    "2026-05": 5454.58, "2026-06": 5552.52, "2026-07": 5637.14, "2026-08": 5781.74,
    "2026-09": 5901.26, "2026-10": 5998.51, "2026-11": 6076.82,
}

# GVK Madde 103 ücret dışı gelir vergisi tarifeleri (üst limit TL, oran)
TAX_BRACKETS: dict[int, list[tuple[float, float]]] = {
    2024: [
        (110_000.0, 0.15),
        (230_000.0, 0.20),
        (580_000.0, 0.27),
        (3_000_000.0, 0.35),
        (float("inf"), 0.40),
    ],
    2025: [
        (158_000.0, 0.15),
        (330_000.0, 0.20),
        (800_000.0, 0.27),
        (4_300_000.0, 0.35),
        (float("inf"), 0.40),
    ],
    # 2026 yeniden değerleme yaklaşık tarifesi (beyan öncesi mali müşavir teyidi önerilir)
    2026: [
        (190_000.0, 0.15),
        (400_000.0, 0.20),
        (1_000_000.0, 0.27),
        (5_300_000.0, 0.35),
        (float("inf"), 0.40),
    ],
}


def load_yi_ufe_table() -> dict[str, float]:
    """Yerleşik TÜİK Yİ-ÜFE tablosunu isteğe bağlı JSON güncellemesiyle birleştirir."""
    table = dict(TUIK_YI_UFE)
    if os.path.exists(_OVERRIDE_PATH):
        try:
            with open(_OVERRIDE_PATH, "r", encoding="utf-8") as f:
                extra = json.load(f)
            if isinstance(extra, dict):
                for k, v in extra.items():
                    if len(str(k)) == 7 and float(v) > 0:
                        table[str(k)] = float(v)
        except Exception:
            pass
    return table


def _previous_month_key(date_str: str) -> str:
    """'YYYY-MM-DD' tarihinden bir önceki takvim ayının 'YYYY-MM' anahtarını döner."""
    dt = datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
    if dt.month == 1:
        return f"{dt.year - 1:04d}-12"
    return f"{dt.year:04d}-{dt.month - 1:02d}"


def _lookup_yi_ufe(month_key: str, table: dict[str, float]) -> tuple[float, str, bool]:
    """
    Verilen ay için Yİ-ÜFE döndürür. Henüz açıklanmadıysa en yakın önceki / son bilinen ayı kullanır.
    Dönüş: (endeks_degeri, kullanilan_ay, tahmini_mi)
    """
    if month_key in table:
        return table[month_key], month_key, False
    sorted_keys = sorted(table.keys())
    if not sorted_keys:
        return 100.0, month_key, True
    if month_key > sorted_keys[-1]:
        latest = sorted_keys[-1]
        return table[latest], latest, True
    if month_key < sorted_keys[0]:
        earliest = sorted_keys[0]
        return table[earliest], earliest, True
    # Ara boşluk varsa bir önceki mevcut ayı al
    prev_keys = [k for k in sorted_keys if k <= month_key]
    pick = prev_keys[-1] if prev_keys else sorted_keys[0]
    return table[pick], pick, True


def calculate_trade_tax_row(trade: dict[str, Any], yi_ufe_table: dict[str, float] | None = None) -> dict[str, Any]:
    """
    Tek bir kapanan FIFO lotu için GVK Mükerrer Md. 81 Yİ-ÜFE endeksleme hesabını yapar.
    %10 eşiği aşılırsa TL alış maliyeti (komisyon hariç) Yİ-ÜFE oranında artırılır.
    """
    table = yi_ufe_table if yi_ufe_table is not None else load_yi_ufe_table()
    adet = float(trade.get("adet") or 0.0)
    alis_fiyat = float(trade.get("alis_fiyati_usd") or 0.0)
    satis_fiyat = float(trade.get("satis_fiyati_usd") or 0.0)
    alis_kur = float(trade.get("alis_kuru") or 0.0)
    satis_kur = float(trade.get("satis_kuru") or 0.0)

    brut_alis_tl = float(
        trade["brut_alis_tl"] if trade.get("brut_alis_tl") is not None else (adet * alis_fiyat * alis_kur)
    )
    brut_satis_tl = float(
        trade["brut_satis_tl"] if trade.get("brut_satis_tl") is not None else (adet * satis_fiyat * satis_kur)
    )

    if trade.get("alis_komisyon_tl") is not None or trade.get("satis_komisyon_tl") is not None:
        komisyon_tl = float(trade.get("alis_komisyon_tl") or 0.0) + float(trade.get("satis_komisyon_tl") or 0.0)
    elif trade.get("kar_tl") is not None:
        komisyon_tl = max(0.0, (brut_satis_tl - brut_alis_tl) - float(trade["kar_tl"]))
    else:
        komisyon_tl = 0.0

    alis_tarihi = str(trade.get("alis_tarihi") or "")[:10]
    satis_tarihi = str(trade.get("satis_tarihi") or "")[:10]

    alis_onceki_ay = _previous_month_key(alis_tarihi)
    satis_onceki_ay = _previous_month_key(satis_tarihi)
    ufe_alis, ufe_alis_ay, est_a = _lookup_yi_ufe(alis_onceki_ay, table)
    ufe_satis, ufe_satis_ay, est_s = _lookup_yi_ufe(satis_onceki_ay, table)

    ufe_artis_orani = ((ufe_satis / ufe_alis) - 1.0) if ufe_alis > 0 else 0.0
    endeksleme_uygulandi = bool(ufe_artis_orani >= 0.10)

    endeksli_alis_tl = brut_alis_tl * (1.0 + ufe_artis_orani) if endeksleme_uygulandi else brut_alis_tl
    ham_kar_tl = brut_satis_tl - brut_alis_tl - komisyon_tl
    endeksli_matrah_tl = brut_satis_tl - endeksli_alis_tl - komisyon_tl
    enflasyon_matrah_indirimi_tl = max(0.0, ham_kar_tl - endeksli_matrah_tl)

    return {
        "sembol": trade.get("sembol", ""),
        "alis_tarihi": alis_tarihi,
        "satis_tarihi": satis_tarihi,
        "alis_onceki_ay": ufe_alis_ay,
        "satis_onceki_ay": ufe_satis_ay,
        "ufe_alis": round(ufe_alis, 2),
        "ufe_satis": round(ufe_satis, 2),
        "ufe_artis_pct": round(ufe_artis_orani * 100.0, 2),
        "yi_ufe_tahmini": bool(est_a or est_s),
        "endeksleme_uygulandi": endeksleme_uygulandi,
        "brut_alis_tl": round(brut_alis_tl, 2),
        "endeksli_alis_tl": round(endeksli_alis_tl, 2),
        "brut_satis_tl": round(brut_satis_tl, 2),
        "komisyon_tl": round(komisyon_tl, 2),
        "ham_kar_tl": round(ham_kar_tl, 2),
        "endeksli_matrah_tl": round(endeksli_matrah_tl, 2),
        "enflasyon_matrah_indirimi_tl": round(enflasyon_matrah_indirimi_tl, 2),
        "kar_usd": round(float(trade.get("kar_usd") or 0.0), 2),
    }


def estimate_turkish_income_tax(net_matrah_tl: float, year: int = 2026) -> dict[str, Any]:
    """Artan oranlı GVK Md. 103 gelir vergisi tarifesine göre yaklaşık vergi hesabı."""
    matrah = float(net_matrah_tl or 0.0)
    if matrah <= 0.0:
        return {
            "year": int(year),
            "matrah_tl": 0.0,
            "vergi_tl": 0.0,
            "efektif_oran_pct": 0.0,
            "ust_dilim_pct": 0.0,
        }

    brackets = TAX_BRACKETS.get(int(year)) or TAX_BRACKETS[max(TAX_BRACKETS.keys())]
    tax = 0.0
    prev_limit = 0.0
    top_rate = 0.15
    for limit, rate in brackets:
        if matrah > prev_limit:
            taxable_slice = min(matrah, limit) - prev_limit
            tax += taxable_slice * rate
            top_rate = rate
            prev_limit = limit
        else:
            break

    eff_pct = (tax / matrah) * 100.0 if matrah > 0 else 0.0
    return {
        "year": int(year),
        "matrah_tl": round(matrah, 2),
        "vergi_tl": round(tax, 2),
        "efektif_oran_pct": round(eff_pct, 2),
        "ust_dilim_pct": round(top_rate * 100.0, 0),
    }


def summarize_annual_tax(closed_trades: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Takvim yılı bazında Yİ-ÜFE endekslemeli vergi matrahı ve tahmini vergi özetini üretir."""
    table = load_yi_ufe_table()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for ct in closed_trades or []:
        yil = str(ct.get("satis_tarihi") or "")[:4]
        if not yil:
            continue
        grouped.setdefault(yil, []).append(calculate_trade_tax_row(ct, yi_ufe_table=table))

    summaries: dict[str, dict[str, Any]] = {}
    for yil in sorted(grouped.keys()):
        rows = grouped[yil]
        ham_kar_tl = round(sum(r["ham_kar_tl"] for r in rows), 2)
        endeksli_matrah_tl = round(sum(r["endeksli_matrah_tl"] for r in rows), 2)
        enflasyon_indirimi_tl = round(sum(r["enflasyon_matrah_indirimi_tl"] for r in rows), 2)
        toplam_komisyon_tl = round(sum(r["komisyon_tl"] for r in rows), 2)
        kar_usd = round(sum(r["kar_usd"] for r in rows), 2)
        endeksli_sayisi = sum(1 for r in rows if r["endeksleme_uygulandi"])
        has_estimate = any(r["yi_ufe_tahmini"] for r in rows)

        year_int = int(yil) if yil.isdigit() else 2026
        tax_info = estimate_turkish_income_tax(max(0.0, endeksli_matrah_tl), year=year_int)
        ham_tax_info = estimate_turkish_income_tax(max(0.0, ham_kar_tl), year=year_int)
        vergi_tasarrufu_tl = round(max(0.0, ham_tax_info["vergi_tl"] - tax_info["vergi_tl"]), 2)

        summaries[yil] = {
            "yil": yil,
            "toplam_islem_sayisi": len(rows),
            "endeksli_islem_sayisi": endeksli_sayisi,
            "has_estimated_index": has_estimate,
            "ham_kar_tl": ham_kar_tl,
            "endeksli_matrah_tl": endeksli_matrah_tl,
            "enflasyon_indirimi_tl": enflasyon_indirimi_tl,
            "toplam_komisyon_tl": toplam_komisyon_tl,
            "kar_usd": kar_usd,
            "tahmini_vergi_tl": tax_info["vergi_tl"],
            "ham_tahmini_vergi_tl": ham_tax_info["vergi_tl"],
            "vergi_tasarrufu_tl": vergi_tasarrufu_tl,
            "efektif_vergi_orani_pct": tax_info["efektif_oran_pct"],
            "ust_dilim_pct": tax_info["ust_dilim_pct"],
            "rows": rows,
        }
    return summaries
