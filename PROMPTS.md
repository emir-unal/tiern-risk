# Prompts (kopyala-yapıştır)

## 0) Repo'yu açan kişi (Claude Code, TierN_Project klasöründe)
```
Bu klasör bir hackathon projesi (Tier-N Supply Chain Risk). CLAUDE.md ve PLAN.md oku. Sonra: (1) git init, .gitignore (.env, __pycache__, .venv, *.pyc), .env.example (OPENAI_API_KEY, NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD), ilk commit; (2) `gh repo create tiern-risk --private --source=. --push`; (3) 3 takım arkadaşını collaborator olarak ekle (kullanıcı adlarını bana sor). Başka hiçbir şey değiştirme. Sonunda repo URL'sini yaz.
```

## C) Claude Max sahibi (entegratör)
```
Repo'yu clone et. CLAUDE.md, PLAN.md ve SPEC_C_MAX.md'yi oku, ben C paketindeyim. SPEC'teki M0'dan başla; her milestone sonunda commit+push et ve kısa durum yaz. Sadece kendi dosyalarını (backend/api.py, sim.py, tests/, README.md) değiştir; diğer dosyalarda sadece M0'daki stub'ları oluştur.
```

## A) Olay + LLM (Pro)
```
Repo'yu clone et, CLAUDE.md ve PLAN.md oku, ben A paketindeyim. Dosyalar: backend/events.py, chat.py, mail_draft.py (stub'lar C'nin M0 push'unda gelecek; gelmediyse sözleşmeye göre kendin oluştur). OpenAI API kullan (model: gpt-4o-mini veya mevcut en ucuz yeterli model, JSON çıktısı zorla). extract_event: data/news_events.json'daki 4 haberde N1 relevant=True (S11, ~4 hafta), N2-N4 relevant=False olmalı; tedarikçi adlarını data/suppliers.csv'den eşle, uydurma yok. chat.answer: sadece graph/sim sonuçlarına dayan, kanıt listesi döndür. draft_email: alternatif tedarikçiye müsaitlik/fiyat/teslim isteyen kısa, profesyonel e-posta, asla gönderme. OPENAI_API_KEY yoksa şablon fallback. Sadece kendi dosyalarını değiştir; küçük commit, pull --rebase, push.
```

## B) Neo4j (Pro)
```
Repo'yu clone et, CLAUDE.md ve PLAN.md oku, ben B paketindeyim. 1) Neo4j Aura Free kurulumu için bana adım adım yol göster, sonra load_neo4j.py'yi çalıştır ve sayıları doğrula. 2) backend/graph.py: get_graph(disrupted) sözleşmedeki şekli döndürsün; affected = bozulan tedarikçiden aşağı akıştaki düğüm/kenarlar (Cypher ile, SUPPLIES zinciri). Neo4j yoksa aynı sonucu CSV'den (networkx değil, saf python) üret. 3) Cypher sorguları: bir ürünün tüm Tier-1/2/3 tedarikçileri, bir malzemenin tek kaynaklı riski, doğrulanmamış (verified=false) bağlar. Hepsini backend/queries.cypher içinde belgele. Sadece kendi dosyalarını değiştir.
```

## D) Dashboard (Pro)
```
Repo'yu clone et, CLAUDE.md ve PLAN.md oku, ben D paketindeyim. app/app.py: Streamlit, backend REST API'sine (varsayılan http://localhost:8000) bağlansın; API yoksa mock JSON ile çalış. Sayfa: haber seçici (N1-N4) + "Analiz et"; yanlış alarm için nedeni göster; bağımlılık grafiği (düz çizgi=doğrulanmış, kesikli=çıkarımsal, etkilenenler kırmızı; pyvis veya graphviz); harita (suppliers lat/lon); hafta kaydırıcısı 2/4/8 ve mitigasyon açık/kapalı karşılaştırma (kayıp metre, marj €, ek maliyet); stok kapsama ve ilk kıtlık günü; alternatif tedarikçi tablosu (ready_in_days, kalifikasyon); e-posta taslakları; varsayımlar kutusu ve "tüm veri sentetiktir" uyarısı; sohbet kutusu (/chat). Temiz, sade. Sadece app/app.py değiştir.
```
