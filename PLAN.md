# Tier-N Supply Chain Risk Intelligence: Plan (4 kişi)

**Tek cümle:** Haber geliyor → LLM olayı çıkarıyor → Neo4j grafiğinde Tier-3→Tier-1→fabrika→ürün izleniyor → simülasyon stok/üretim/€ etkisini hesaplıyor → alternatif tedarikçi + taslak e-posta + dashboard.

**Jüriye vurgulanacaklar (dokümandan):** (1) doğrulanmış vs. çıkarımsal bağımlılık ayrımı, (2) varsayımların açık yazılması, (3) 2 / 4 / 8 hafta senaryoları, (4) etkileşimli dashboard.

## Mimari
```
news_events.json / RSS ──► [A] Olay çıkarımı (LLM) ──► {company, material?, weeks, location}
                                         │
data/*.csv ──► [B] Neo4j grafiği ◄───────┤  (load_neo4j.py)
                     │ Cypher / GraphRAG
                     ▼
              [C] sim.py (hazır) ──► JSON sonuç ──► [D] Dashboard + sohbet + e-posta taslağı
```
Grafik şeması: `(Supplier|Plant)-[:SUPPLIES {material,share,lead_days,verified,evidence}]->(...)`,
`(Product)-[:USES]->(Material)`, `(Product)-[:MADE_AT]->(Plant)`, `(Plant)-[:HOLDS {stock_t,...}]->(Material)`, `(Supplier)-[:CAN_SUPPLY {...}]->(Material)`.

## İş paylaşımı
| Kişi | Paket | Çıktı |
|---|---|---|
| **1 (Claude Max): Entegratör** | **C: Simülasyon + API.** `sim.py` üstüne FastAPI (`/event`, `/simulate`, `/chat`), uçtan uca bağlama | çalışan backend |
| **2 (Pro)** | **B: Neo4j.** Aura Free kaydı, `load_neo4j.py` çalıştır, Cypher sorguları (etkilenen ürünler, yol izleme), harita için koordinatlar | grafik + sorgu kütüphanesi |
| **3 (Pro)** | **A: Olay + LLM.** Haber → yapılandırılmış olay (OpenAI), GraphRAG sohbet ("Ana polimer tedarikçisi 4 hafta teslim edemezse?"), taslak tedarikçi e-postası, Open-Meteo hava, haber filtreleme (N2/N3/N4 yanlış alarm olmamalı) | `events.py`, `chat.py`, `mail_draft.py` |
| **4 (Pro)** | **D: Dashboard.** Streamlit (hızlı) veya React: bağımlılık grafiği (doğrulanmış=düz, çıkarımsal=kesik çizgi), harita, senaryo kaydırıcısı 2/4/8 hafta, önce/sonra (mitigasyon), € etki, demo akışı | `app.py` |

OpenAI token'ları: runtime LLM çağrıları (olay çıkarımı, sohbet, e-posta). Claude: kod yazımı. Pro hesapları limite takılırsa küçük, bağımsız parçalar verin.

## Zaman çizelgesi (teslim saatini organizatörden doğrulayın!)
1. **İlk 60 dk:** herkes repoyu kurar, `python3 gen_data.py`, Neo4j yüklenir, sözleşmeler sabitlenir (sim JSON formatı aşağıda).
2. **60–150 dk:** her paket kendi parçasını bitirir (mock verilerle bağımsız çalışabilir).
3. **150–210 dk:** entegrasyon, uçtan uca 7 adımlı demo.
4. **Son 60 dk:** demo provası, README, yedek video/ekran kaydı, kod dondurma.

## Demo akışı (dokümandaki 7 adım)
1. Haber N1 gelir → şirket (Polyvest) ve malzeme (PE100/PP) tanınır. N2–N4 yanlış alarm olarak elenir.
2. Grafikte Tier-3 (Rhine Crackers) → Tier-2 (Polyvest) → Tier-1 (Rhein, Baltic) → Hamm/Poznań → ürünler izlenir; **Baltic→Polyvest bağı "çıkarımsal"** diye işaretlenir.
3. Stok kapsama: Hamm PE100 yaklaşık 8 gün tam kapsam, kısmi tedarik kaybında ~26. günde kıtlık.
4. 4 haftalık senaryo (kaydırıcı 2/4/8).
5. Mitigasyonsuz: ~182k m kayıp, ~394k € marj. Mitigasyonla: ~19k m, ~51k € marj + ~65k € ek maliyet (spot alım). 8 hafta: 663k m → 53k m.
6. Alternatif: Gulf/Iberia hemen (kalifikasyon gerekmez, ama kapasite sınırlı), Adria/Egeus/AsiaPoly 30–45 gün kalifikasyon gerektirir.
7. Taslak e-postalar (müsaitlik, fiyat, teslim) + öneri.

## Sim çıktı sözleşmesi (`sim.simulate(supplier_id, weeks, mitigate)`)
`affected_paths[]`, `inventory_coverage_days{}`, `first_shortage_day{}`, `affected_products[]`, `total_lost_meters/margin_eur/revenue_eur`, `mitigation_extra_cost_eur`, `mitigation_volumes_t{}`.

## Varsayımlar (dashboard'da gösterilecek; dürüstlük puan getirir)
Tüm veri sentetik (`gen_data.py`). Pay (share) oranları tedarik bağımlılığı olarak alınır. Gecikme = lead_days + tedarikçinin buffer_days toplamı. Alternatif kapasite sınırlı (sektör genelinde kıtlık). PE100/PP için yeni tedarikçide kalifikasyon süresi var. Stok yalnızca kayıp girdi kadar azalır.

## Riskler / açık sorular
- **Organizatör hazır veri seti verirse** `data/*.csv` şemasına dönüştürüp `load_neo4j.py`'yi uyarlayın. Zaman kazandırır.
- Teslim saati, jüri kriterleri, sunum süresi bilinmiyor → kick-off'ta sorun.
- Neo4j Aura Free kaydı birkaç dakika sürer, erken yapın. GDELT/RSS canlı bağlantı opsiyonel; demo için `news_events.json` yeter.
- Yedek plan: ağ sorun çıkarırsa Neo4j yerine NetworkX ile aynı sorgular (sim.py zaten grafiği bağımsız hesaplıyor).

## Hazır olanlar
`gen_data.py` (sentetik veri), `data/*.csv` + `news_events.json`, `sim.py` (test edildi), `load_neo4j.py` (sözdizimi kontrol edildi, Neo4j'e karşı çalıştırılmadı).
