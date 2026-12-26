"""
Sayfa 10: 🧠 AI Uzman Analist & Kalıcı Hafıza Merkezi
Gerçek araç-çağırmalı (agentic) çok turlu yapay zekâ stratejisti, akışkan sohbet baloncukları
ve tıklayınca açılan kalıcı hafıza/oturum mimarisi.
"""
import os
import sys
import streamlit as st

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from web.components.ai_analyst import (
    add_memory_note,
    ask_ai_analyst,
    create_new_session,
    delete_memory_note,
    delete_session,
    get_active_session,
    load_ai_memory,
    load_ai_provider_config,
    load_chat_sessions,
    save_ai_provider_config,
    switch_session,
    test_ai_provider_connection,
)
from web.components.ui import (
    ACCENT,
    AMBER,
    BLUE,
    BORDER,
    CARD,
    CARD_2,
    GREEN,
    MUTED,
    RED,
    TEXT,
    badge,
    esc,
    esc_dollars,
    page_header,
    section,
)

# ─── KURUMSAL ARAYÜZ STİLLERİ (SADE, KOMPAKT, PROFESYONEL) ───
st.markdown(
    """
    <style>
    /* Tek tık hızlı analiz butonları için kurumsal kompakt görünüm */
    div[data-testid="stHorizontalBlock"] .stButton > button {
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.84rem !important;
        padding: 0.42rem 0.65rem !important;
        transition: all 0.18s ease-in-out !important;
        border: 1px solid rgba(148, 163, 184, 0.22) !important;
    }
    div[data-testid="stHorizontalBlock"] .stButton > button:hover {
        border-color: #38bdf8 !important;
        transform: translateY(-1px);
        box-shadow: 0 4px 12px rgba(56, 189, 248, 0.15) !important;
    }
    /* Tıklayınca büyüyen (Expander) kutular için sade başlık stili */
    div[data-testid="stExpander"] {
        border-radius: 10px !important;
        border: 1px solid rgba(148, 163, 184, 0.16) !important;
        background: rgba(15, 23, 42, 0.45) !important;
        margin-bottom: 6px !important;
    }
    div[data-testid="stExpander"] summary {
        font-size: 0.88rem !important;
        font-weight: 600 !important;
        padding: 0.55rem 0.85rem !important;
    }
    /* Aktif Analist Yanıt Kartı */
    .spp-active-answer-header {
        background: linear-gradient(90deg, rgba(16, 185, 129, 0.14) 0%, rgba(56, 189, 248, 0.08) 100%);
        border-left: 4px solid #10b981;
        border-radius: 8px;
        padding: 10px 14px;
        margin-bottom: 10px;
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ─── ÜST BAŞLIK & KOMPAKT DURUM ŞERİDİ ───
page_header(
    "🧠 AI Uzman Stratejist · Doğal Sohbet & Canlı Quant Ajan",
    "Selamlaşmadan karmaşık hisse ve FIFO portföy stratejilerine kadar mesajının amacını anlayan, ihtiyaç duyduğunda canlı veri araçlarını çağıran akıllı analist.",
)

mem_data = load_ai_memory()
sessions_data = load_chat_sessions()
active_session = get_active_session()
ai_cfg = load_ai_provider_config()

mem_count = len(mem_data.get("memory_notes", []))
ctx_syms = active_session.get("context_symbols", []) or mem_data.get("last_context", {}).get("last_symbols", [])
has_cloud_key = any([ai_cfg.get("gemini_api_key"), ai_cfg.get("groq_api_key"), ai_cfg.get("openai_api_key")])
engine_status_txt = "Bulut LLM Ajanı + Canlı Araçlar" if has_cloud_key else "Yerleşik Quant & Sohbet Motoru"

top_c1, top_c2 = st.columns([4.4, 1])
with top_c1:
    st.markdown(
        f"""
        <div class='spp-card' style='padding:10px 14px; margin-bottom:10px;'>
            <div class='spp-row'>
                <div style='display:flex; gap:8px; flex-wrap:wrap; align-items:center;'>
                    {badge(f"🧠 Kalıcı Hafıza ({mem_count} Kayıt)", GREEN)}
                    {badge(f"⚡ {engine_status_txt}", ACCENT)}
                    {badge(f"🎯 Bağlam: {', '.join(ctx_syms[:5])}" if ctx_syms else "🎯 Bağlam: Genel Sohbet", BLUE)}
                </div>
                <div class='spp-muted' style='font-size:0.82rem;'>Oturum: <b>{esc(active_session.get('title', 'Ana Masa'))}</b></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with top_c2:
    if st.button("🔄 Yeni Sohbet", key="btn_new_sess_top", use_container_width=True, help="Kalıcı hafızayı koruyarak temiz bir sohbet sayfası açar."):
        create_new_session()
        st.session_state.pop("active_answer_data", None)
        st.rerun()

tab_chat, tab_memory, tab_settings = st.tabs([
    "💬 Stratejist Sohbeti",
    f"🧠 Kalıcı Hafıza & Oturumlar ({mem_count})",
    "⚙️ AI Motoru Ayarları",
])


def _render_assistant_bubble(msg: dict, key_suffix: str):
    """Asistan baloncuğunun içeriğini, araç rozetlerini ve opsiyonel telemetri özetini çizer."""
    raw_content = msg.get("content", "") or msg.get("response", "")
    if "<!-- DETAILS_SPLIT -->" in raw_content:
        main_part, detail_part = raw_content.split("<!-- DETAILS_SPLIT -->", 1)
        st.markdown(esc_dollars(main_part.strip()))
        if detail_part.strip():
            with st.expander("📐 Detaylı Teknik Tablo, Çarpanlar & Senaryo Haritası", expanded=False):
                st.markdown(esc_dollars(detail_part.strip()))
    else:
        st.markdown(esc_dollars(raw_content))

    if msg.get("api_warning"):
        st.warning(f"⚠️ {msg['api_warning']} — yerleşik quant motoruyla yanıtlandı.")

    meta = []
    if msg.get("timestamp"):
        meta.append(f"🕒 {msg['timestamp']}")
    if msg.get("engine"):
        meta.append(f"⚡ {msg['engine']}")
    if msg.get("tools_used"):
        meta.append(f"🔧 {', '.join(msg['tools_used'])}")
    if meta:
        st.caption(" · ".join(meta))

    t_cards = msg.get("telemetry_cards", [])
    show_pin = bool(t_cards) or len(raw_content.strip()) > 120
    if t_cards or show_pin:
        c_a, c_b = st.columns([3.4, 1])
        with c_a:
            if t_cards:
                with st.expander(f"📊 Kullanılan Canlı Piyasa Verisi ({len(t_cards)} Hisse)", expanded=False):
                    for tc in t_cards:
                        cur = tc.get("currency", "$")
                        fpe_txt = f"{tc['forward_pe']:.1f}x" if tc.get("forward_pe") else "—"
                        st.markdown(esc_dollars(
                            f"**`{tc['symbol']}`** — **{cur}{tc.get('price', 0):,.2f}** ({tc.get('daily_chg_pct', 0):+.2f}%) · "
                            f"RSI: **{tc.get('rsi14', 0):.0f}** · İleri F/K: **{fpe_txt}** · {tc.get('state_badge', '—')} · "
                            f"1. Kademe: `{tc.get('zone1', '—')}` · Hedef: `{tc.get('target1', '—')}` · Stop: `{tc.get('stop', '—')}`"
                        ))
        with c_b:
            if show_pin and st.button("📌 Sabitle", key=f"pin_{key_suffix}", use_container_width=True):
                syms = msg.get("symbols", [])
                add_memory_note(
                    title=f"Sabitlenen Analiz: {', '.join(syms) if syms else 'Strateji'} ({msg.get('timestamp', 'Canlı')})",
                    content=raw_content.replace("<!-- DETAILS_SPLIT -->", " ")[:500].replace("\n", " "),
                    category="SABITLENEN_ANALIZ",
                    symbols=syms,
                    pinned=True,
                )
                st.toast("Analiz kalıcı hafızaya sabitlendi!", icon="🧠")


# ═══════════════════════════════════════════════════════════════════════
# SEKME 1: AKIŞKAN SOHBET BALONCUKLU AI STRATEJİST MASASI
# ═══════════════════════════════════════════════════════════════════════
with tab_chat:
    triggered_query: str | None = None

    # ─── 1. İSTEĞE BAĞLI HIZLI HİSSE ANALİZİ & HAZIR SORULAR (KOMPAKT KUTU) ───
    DEFAULT_WATCHLIST = ["MU", "SNDK", "COHR", "DRAM", "TTWO", "MRVL", "VST", "BE", "RKLB", "AVGO", "NVDA", "EOG", "SARAE.IS", "AMD", "PLTR", "TSLA", "AAPL", "MSFT"]
    default_sel = [s for s in (ctx_syms[:3] if ctx_syms else ["MU", "COHR", "MRVL"]) if s in DEFAULT_WATCHLIST] or ["MU", "COHR"]

    with st.expander("⚡ Tek Tık Hızlı Hisse Analizi & Hazır Sorular (İsteğe Bağlı)", expanded=False):
        sel_col1, sel_col2 = st.columns([2.8, 1.3])
        with sel_col1:
            selected_tickers = st.multiselect(
                "🎯 Hızlı Analiz İçin Hedef Hisse(ler)",
                options=DEFAULT_WATCHLIST,
                default=default_sel,
                help="Aşağıdaki tek tık analiz butonları burada seçtiğin hisse(ler) için anında canlı hesaplama yapar.",
            )
        with sel_col2:
            custom_ticker = st.text_input(
                "➕ Özel Sembol Ekle",
                placeholder="Örn: SMCI, THYAO.IS",
                help="Listede olmayan bir ABD veya BIST (.IS) hissesi yazabilirsin.",
            )

        target_List = list(selected_tickers)
        if custom_ticker.strip():
            for ct in custom_ticker.replace(";", ",").split(","):
                ct_clean = ct.strip().upper()
                if ct_clean and ct_clean not in target_List:
                    target_List.append(ct_clean)
        if not target_List:
            target_List = ["MU", "COHR"]
        target_str = ", ".join(target_List)

        b1, b2, b3, b4, b5, b6 = st.columns(6)
        with b1:
            if st.button("📈 Yükselişi Korur mu?", key="qa_dir", use_container_width=True):
                triggered_query = f"{target_str} yükselişi koruyarak ilerleyecek mi, yoksa daha da düşme ihtimali var mı?"
        with b2:
            if st.button("📉 Şişti mi / Kaça Düşer?", key="qa_pull", use_container_width=True):
                triggered_query = f"{target_str} şu anda çok şişti mi ve toparlayıp ortalama kaçlara düşer?"
        with b3:
            if st.button("🏦 Uzman Analist & Hedef", key="qa_anl", use_container_width=True):
                triggered_query = f"{target_str} için uzman analistlerin görüşleri, hedef fiyat aralığı ve son kurum tavsiyeleri neler?"
        with b4:
            if st.button("⚔️ Hisseleri Kıyasla", key="qa_cmp", use_container_width=True):
                cmp_syms = target_str if len(target_List) >= 2 else "COHR, MRVL, BE, RKLB"
                triggered_query = f"{cmp_syms} hisselerini güncel verilerle kıyasla, hangisi daha güçlü ve alınır?"
        with b5:
            if st.button("📅 Bilanço & Takvim", key="qa_earn", use_container_width=True):
                triggered_query = f"{target_str} bilanço sonuçları ne durumda, beklentileri aştı mı ve sıradaki bilanço takvimi ne?"
        with b6:
            if st.button("💼 Midas FIFO Portföyüm", key="qa_fifo", use_container_width=True):
                triggered_query = "Midas portföyümdeki MU lotlarımı, FIFO kuralına göre ilk satılacak lotu ve kâr/zarar durumumu analiz et."

        st.divider()
        preset_questions = [
            ("🔬 Micron (MU) Dip & Trend Analizi", "MU uzun düşüşlerden sonra yükselişe başladı ama bu yükselişi koruyarak ilerleyecek mi, daha da düşme ihtimali var mı?"),
            ("🚀 COHR, MRVL & BE Ralli ve Soğuma Testi", "COHR, MRVL ve BE güzel artış yakaladılar; şu anda çok şiştiler mi, toparlayıp ortalama kaçlara düşerler ve uzman analist görüşleri ne?"),
            ("⚔️ COHR, MRVL, BE, RKLB 4'lü Seçim", "COHR, MRVL, BE, RKLB hisselerini güncel verilerle analiz et, iki tanesini alacağım hangileri olmalı?"),
            ("🇹🇷 SARAE.IS Toparlanma Takvimi", "SARAE enerji halka arzdan sonra ciddi düştü, 70-80 TL bandına geri toparlanması ne zaman olur?"),
            ("🎯 Günün Dip Avcısı & AI Fırsatları", "Bugün takip listemizde Dip Avcısı ve Üçlü Bariyer AI'ya göre en iyi alım fırsatları hangileri?"),
        ]
        p_cols = st.columns(2)
        for idx, (short_lbl, full_q) in enumerate(preset_questions):
            with p_cols[idx % 2]:
                if st.button(f"▶️ {short_lbl}", key=f"preset_q_{idx}", use_container_width=True, help=full_q):
                    triggered_query = full_q

    # ─── 2. AKIŞKAN SOHBET AKIŞI (BALONCUKLAR) ───
    messages = active_session.get("messages", [])
    sess_id = active_session.get("id", "s")

    if not messages:
        _u = st.session_state.get("user") or {}
        _uname = str(_u.get("username") or "").strip()
        _greet_name = "Talha" if _uname.lower() in ("talha", "talha6641") else (_uname.title() if _uname else "Hoş Geldin")
        _greet_lead = f"Selam {_greet_name}!" if _uname else "Selam!"
        with st.chat_message("assistant", avatar="🧠"):
            st.markdown(
                f"{_greet_lead} 👋 Ben **StockPredictionPro AI Stratejist**'in.\n\n"
                "Benimle normal sohbet edebilir, kavramsal finans soruları sorabilir ya da istediğin ABD / BIST hissesini analiz ettirebilirsin. "
                "Ben sadece gerçekten ihtiyaç duyduğumda canlı piyasa, bilanço veya FIFO araçlarını çalıştırıyorum."
            )
        st.caption("Hızlı başlamak için bir örnek seçebilir veya alttaki kutuya yazabilirsin:")
        sc1, sc2, sc3, sc4 = st.columns(4)
        with sc1:
            if st.button("🌍 Piyasa & VIX durumu", key="start_macro", use_container_width=True):
                triggered_query = "Bugün genel piyasa ve VIX korku rejimi nasıl?"
        with sc2:
            if st.button("🔬 MU ne durumda?", key="start_mu", use_container_width=True):
                triggered_query = "MU bugün nasıl, kritik seviyeleri neler?"
        with sc3:
            if st.button("💼 Midas FIFO portföyüm", key="start_fifo", use_container_width=True):
                triggered_query = "Midas FIFO portföyümü özetler misin?"
        with sc4:
            if st.button("🎯 Bugün fırsat var mı?", key="start_opp", use_container_width=True):
                triggered_query = "Bugün takip listemizde en güçlü fırsatlar hangileri?"
    else:
        for i, msg in enumerate(messages):
            role = msg.get("role", "user")
            if role == "user":
                with st.chat_message("user", avatar="🧑‍💻"):
                    st.markdown(esc_dollars(msg.get("content", "")))
                    if msg.get("timestamp"):
                        st.caption(f"🕒 {msg['timestamp']}")
            else:
                with st.chat_message("assistant", avatar="🧠"):
                    _render_assistant_bubble(msg, f"{sess_id}_{i}_{msg.get('id', i)}")

    # ─── 3. ALTTAKİ SOHBET GİRİŞ ÇUBUĞU ───
    user_input = st.chat_input(
        "Mesajını doğal dille yaz... (Örn: Selam / MU bugün nasıl? / RSI 30 ne demek? / Portföyümü incele)"
    )
    if user_input:
        triggered_query = user_input

    if "ai_pending_query" in st.session_state and not triggered_query:
        triggered_query = st.session_state.pop("ai_pending_query")

    if triggered_query:
        with st.chat_message("user", avatar="🧑‍💻"):
            st.markdown(esc_dollars(triggered_query))

        with st.chat_message("assistant", avatar="🧠"):
            with st.status("🧠 Mesajın değerlendiriliyor...", expanded=False) as status_box:
                res = ask_ai_analyst(
                    triggered_query,
                    status_callback=lambda txt: status_box.update(label=txt, state="running"),
                )
                status_box.update(label="✅ Hazır", state="complete", expanded=False)

        st.rerun()


# ═══════════════════════════════════════════════════════════════════════
# SEKME 2: KALICI HAFIZA DEFTERİ & GEÇMİŞ OTURUMLAR
# ═══════════════════════════════════════════════════════════════════════
with tab_memory:
    col_m1, col_m2 = st.columns([1.6, 1])

    with col_m1:
        section("🧠 Kalıcı Hafızadaki Kayıtlı Analizler & Kurallar")
        st.caption(
            "Buradaki kayıtlar asla silinmez; tümü başlık halinde kapalıdır, üzerine tıkladığında detayları büyür."
        )

        for note in mem_data.get("memory_notes", []):
            nid = note.get("id", "")
            cat = note.get("category", "GENEL")
            ndate = note.get("date", "")
            nsyms = ", ".join(note.get("symbols", []))
            ntitle = note.get("title", "")
            ncontent = note.get("content", "")

            with st.expander(f"{'📌 ' if note.get('pinned') else ''}{ntitle}  ·  {ndate}", expanded=False):
                st.markdown(
                    f"<div style='display:flex; gap:6px; margin-bottom:6px;'>{badge(cat, ACCENT)}{badge(nsyms, BLUE) if nsyms else ''}</div>",
                    unsafe_allow_html=True,
                )
                st.markdown(esc_dollars(ncontent))
                if st.button("🗑️ Bu kaydı sil", key=f"del_mem_{nid}"):
                    delete_memory_note(nid)
                    st.rerun()

    with col_m2:
        section("➕ Hafızaya Yeni Kural / Not Ekle")
        with st.form("add_manual_memory_form", clear_on_submit=True):
            m_title = st.text_input("Başlık", placeholder="Örn: COHR 1. Kademe Alımım")
            m_syms = st.text_input("İlgili Hisseler (virgülle)", placeholder="Örn: COHR, MRVL")
            m_cat = st.selectbox("Kategori", ["PORTFOY_KARARI", "STRATEJI_KURALI", "BILANCO_SONUCU", "BIST_ANALIZ", "KULLANICI_NOTU"])
            m_content = st.text_area("Detay / Kural", placeholder="Örn: COHR hissesinden $209 maliyetle 2 adet aldım, hedefim $260.")
            if st.form_submit_button("💾 Kalıcı Hafızaya Kaydet", type="primary", use_container_width=True):
                if m_title.strip() and m_content.strip():
                    sym_list = [s.strip().upper() for s in m_syms.split(",") if s.strip()]
                    add_memory_note(m_title, m_content, m_cat, sym_list, pinned=True)
                    st.success("Kalıcı hafızaya eklendi!")
                    st.rerun()
                else:
                    st.warning("Başlık ve içerik alanlarını doldurun.")

        st.divider()
        section("🗂️ Sohbet Oturumları Geçmişi")
        for sess in sessions_data.get("sessions", []):
            sid = sess.get("id")
            is_active = sid == sessions_data.get("active_session_id")
            msg_cnt = len(sess.get("messages", []))
            s_col1, s_col2 = st.columns([3.5, 1])
            with s_col1:
                btn_lbl = f"{'🟢 ' if is_active else '💬 '}{sess.get('title')} ({msg_cnt} mesaj)"
                if st.button(btn_lbl, key=f"sw_sess_{sid}", use_container_width=True, type="primary" if is_active else "secondary"):
                    switch_session(sid)
                    st.session_state.pop("active_answer_data", None)
                    st.rerun()
            with s_col2:
                if st.button("🗑️", key=f"del_sess_{sid}", help="Bu sohbet oturumunu sil", use_container_width=True):
                    delete_session(sid)
                    st.session_state.pop("active_answer_data", None)
                    st.rerun()


# ═══════════════════════════════════════════════════════════════════════
# SEKME 3: AI MOTORU & BULUT LLM AYARLARI
# ═══════════════════════════════════════════════════════════════════════
with tab_settings:
    section("⚙️ Yapay Zeka Motoru & Opsiyonel Bulut LLM Bağlantısı")

    if "ai_settings_saved_msg" in st.session_state:
        saved_ok, saved_msg = st.session_state.pop("ai_settings_saved_msg")
        if saved_ok:
            st.success(saved_msg)
        else:
            st.warning(saved_msg)

    if has_cloud_key:
        active_prov_label = (
            f"Google Gemini ({ai_cfg.get('gemini_model', 'gemini-3.8-flash')})"
            if ai_cfg.get("gemini_api_key")
            else (
                f"Groq ({ai_cfg.get('groq_model', 'llama-3.3-70b-versatile')})"
                if ai_cfg.get("groq_api_key")
                else f"OpenAI ({ai_cfg.get('openai_model', 'gpt-4o')})"
            )
        )
        st.success(
            f"🟢 **Bulut LLM + Canlı Quant Motoru Aktif!** Şu an **{active_prov_label}** anahtarın tanımlı ve devrede."
        )
    else:
        st.info(
            "💡 **Bilgi:** Sistem şu an **Soru Odaklı Kurumsal Quant & Hafıza Motoru** ile hiçbir harici anahtara ihtiyaç duymadan "
            "sorunun tam odağını (düşüş/soğuma seviyesi, ralli devam olasılığı, uzman analist hedefleri, bilanço veya FIFO portföy) "
            "tespit edip canlı verilerle yanıtlamaktadır. İstersen aşağıdan ücretsiz **Google Gemini** veya **Groq** anahtarı da ekleyebilirsin."
        )

    gem_models = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-4-hydrogen", "gemini-2.5-flash", "gemini-2.5-pro"]
    saved_gem_model = ai_cfg.get("gemini_model", "gemini-3.8-flash")
    if saved_gem_model and saved_gem_model not in gem_models:
        gem_models.insert(0, saved_gem_model)
    gem_idx = gem_models.index(saved_gem_model) if saved_gem_model in gem_models else 0

    groq_models = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
    saved_groq_model = ai_cfg.get("groq_model", "llama-3.3-70b-versatile")
    groq_idx = groq_models.index(saved_groq_model) if saved_groq_model in groq_models else 0

    oai_models = ["gpt-4o", "gpt-4o-mini"]
    saved_oai_model = ai_cfg.get("openai_model", "gpt-4o")
    oai_idx = oai_models.index(saved_oai_model) if saved_oai_model in oai_models else 0

    with st.form("ai_provider_settings_form"):
        prov = st.selectbox(
            "Tercih Edilen Motor",
            options=["auto", "gemini", "groq", "openai"],
            index=["auto", "gemini", "groq", "openai"].index(ai_cfg.get("provider", "auto")) if ai_cfg.get("provider") in ["auto", "gemini", "groq", "openai"] else 0,
            format_func=lambda x: {
                "auto": "🔄 Otomatik (Anahtar Varsa Bulut LLM + Canlı Quant, Yoksa Soru Odaklı Quant Motoru)",
                "gemini": "✨ Google Gemini (3.8 Flash / 4 Hydrogen) + Canlı Quant Telemetri",
                "groq": "⚡ Groq (Llama-3.3-70B Versatile) + Canlı Quant Telemetri",
                "openai": "🧠 OpenAI (GPT-4o) + Canlı Quant Telemetri",
            }[x],
        )

        c_g1, c_g2 = st.columns([2, 1])
        with c_g1:
            gem_key = st.text_input("Google Gemini API Key (Ücretsiz: aistudio.google.com)", value=ai_cfg.get("gemini_api_key", ""), type="password")
        with c_g2:
            gem_model = st.selectbox("Gemini Modeli", gem_models, index=gem_idx)

        c_q1, c_q2 = st.columns([2, 1])
        with c_q1:
            groq_key = st.text_input("Groq API Key (Ücretsiz: console.groq.com)", value=ai_cfg.get("groq_api_key", ""), type="password")
        with c_q2:
            groq_model = st.selectbox("Groq Modeli", groq_models, index=groq_idx)

        c_o1, c_o2 = st.columns([2, 1])
        with c_o1:
            oai_key = st.text_input("OpenAI API Key (Opsiyonel)", value=ai_cfg.get("openai_api_key", ""), type="password")
        with c_o2:
            oai_model = st.selectbox("OpenAI Modeli", oai_models, index=oai_idx)

        if st.form_submit_button("💾 AI Motor Ayarlarını Kaydet ve Bağlantıyı Doğrula", type="primary", use_container_width=True):
            new_cfg = {
                "provider": prov,
                "gemini_api_key": gem_key.strip(),
                "gemini_model": gem_model,
                "groq_api_key": groq_key.strip(),
                "groq_model": groq_model,
                "openai_api_key": oai_key.strip(),
                "openai_model": oai_model,
            }
            save_ai_provider_config(new_cfg)
            ok, status_msg = test_ai_provider_connection(new_cfg)
            st.session_state["ai_settings_saved_msg"] = (ok, status_msg)
            st.rerun()
