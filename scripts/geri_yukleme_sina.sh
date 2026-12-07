#!/bin/sh
# =============================================================================
# SerInvest — geri yükleme sınaması (yedek servisinin kapsayıcısında çalışır)
#
# "Denenmeden yedek yedek sayılmaz" (PLAN_2026-10 Faz 4): en yeni doğrulanmış
# yedeği CANLIYA DOKUNMADAN gerçekten geri yükler ve canlıyla karşılaştırır.
#
#   1. oracle-data ve tefas-data arşivleri geçici klasöre açılır.
#      Yedek alınmadan önce son değişmiş her canlı dosya yedekte BİREBİR olmalı;
#      sonradan değişenler yedekte bulunmalı ve boş olmamalı.
#   2. Tahmin günlüğü ve gölge sınav kaydı (geri getirilemez kayıtlar): yedekteki
#      her satırın anahtarı canlıda da olmalı.
#   3. Postgres dökümü kapsayıcı içinde ayrı, geçici bir sunucuya yüklenir
#      (ağa kapalı, yalnız yerel soket). Tablolar ve satır sayıları canlıyla
#      karşılaştırılır. Canlı veritabanına yalnız SELECT gider.
#
# Sonuç backups/geri_yukleme_sinama.jsonl'a bir satır olarak eklenir; haftalık
# özet ("Bu hafta") son sınamayı gösterir, 31 günü geçince uyarır.
#
# Kullanım:  docker exec serinvest-yedek sh /geri_yukleme_sina.sh [YYYYMMDD]
# Çıkış kodu: 0 geçti, 1 kaldı.
# =============================================================================
set -u
KOK=/yedek/otomatik
KAYIT=/yedek/geri_yukleme_sinama.jsonl
IS=/tmp/geri_yukleme_sinama
PGP=55432
PAY=120   # sn — yedek alınırken değişmiş olabilecek dosyalar için pay

temizle() {
    [ -f "$IS/pg/postmaster.pid" ] && su-exec postgres pg_ctl -D "$IS/pg" -m fast stop >/dev/null 2>&1
    rm -rf "$IS"
}
trap temizle EXIT
trap 'exit 1' INT TERM

gun=${1:-}
if [ -z "$gun" ]; then
    for d in $(ls -1d "$KOK"/[0-9]* 2>/dev/null | sort -r); do
        [ -f "$d/TAMAM" ] && { gun=$(basename "$d"); break; }
    done
fi
Y="$KOK/$gun"
if [ -z "$gun" ] || [ ! -f "$Y/TAMAM" ]; then
    echo "[sınama] HATA: doğrulanmış yedek bulunamadı ($Y)"; exit 1
fi

basla=$(date +%s)
rm -rf "$IS"; mkdir -p "$IS/acik"
: > "$IS/sorunlar"; : > "$IS/uyarilar"
sorun() { echo "$*" >> "$IS/sorunlar"; echo "[sınama] SORUN: $*"; }
uyari() { echo "$*" >> "$IS/uyarilar"; echo "[sınama] uyarı: $*"; }
echo "[sınama] $(date '+%F %T') başladı — yedek $gun ($(cat "$Y/TAMAM"))"

# ── 1. Klasör arşivleri ──────────────────────────────────────────────────────
# karsilastir AD → AD_JSON değişkeni: {"dosya":..,"ayni":..,"sonradan":..,"yeni":..}
karsilastir() {
    ad=$1; ref="$Y/$ad.tar.gz"; canli="/kaynak/$ad"; acik="$IS/acik/$ad"
    if ! tar xzf "$ref" -C "$IS/acik" 2>/dev/null; then
        sorun "$ad arşivi açılamadı"; eval "${2}='null'"; return
    fi
    refT=$(stat -c %Y "$ref")
    dosya=$(find "$acik" -type f | wc -l)
    [ "$dosya" -gt 0 ] || sorun "$ad arşivi boş"
    ayni=0; sonradan=0; yeni=0
    find "$canli" -type f > "$IS/liste"
    while read -r f; do
        g="$acik${f#"$canli"}"; ad_f="${f#"$canli"/}"
        mt=$(stat -c %Y "$f")
        if [ "$mt" -lt $((refT - PAY)) ]; then
            # yedekten önce son değişmiş → yedekte birebir olmalı
            if [ ! -f "$g" ]; then sorun "$ad: yedekte yok: $ad_f"
            elif cmp -s "$f" "$g"; then ayni=$((ayni + 1))
            else sorun "$ad: yedekteki kopya farklı: $ad_f"
            fi
        elif [ -f "$g" ]; then
            # yedekten sonra değişmiş → yedekte olmalı, boş olmamalı
            if [ -s "$f" ] && [ ! -s "$g" ]; then sorun "$ad: yedekteki kopya boş: $ad_f"
            else sonradan=$((sonradan + 1))
            fi
        else
            yeni=$((yeni + 1))   # yedekten sonra oluşmuş
        fi
    done < "$IS/liste"
    echo "[sınama] $ad: $dosya dosya — $ayni birebir, $sonradan sonradan değişmiş, $yeni yeni"
    eval "${2}='{\"dosya\":$dosya,\"ayni\":$ayni,\"sonradan\":$sonradan,\"yeni\":$yeni}'"
}
karsilastir oracle-data ORACLE_JSON
karsilastir tefas-data TEFAS_JSON

# ── 2. Geri getirilemez kayıtlar: yedekteki her anahtar canlıda olmalı ───────
# anahtar DOSYA ALANLAR ETIKET DEGISKEN
anahtar() {
    y="$IS/acik/oracle-data/$1"; c="/kaynak/oracle-data/$1"
    if [ ! -f "$y" ]; then sorun "$3 yedekte yok"; eval "${4}='null'"; return; fi
    awk -F, -v a="$2" 'NR>1{n=split(a,k," "); s=""; for(i=1;i<=n;i++) s=s $(k[i]) ","; print s}' "$y" | sort -u > "$IS/a_y"
    awk -F, -v a="$2" 'NR>1{n=split(a,k," "); s=""; for(i=1;i<=n;i++) s=s $(k[i]) ","; print s}' "$c" | sort -u > "$IS/a_c"
    ny=$(wc -l < "$IS/a_y"); nc=$(wc -l < "$IS/a_c")
    eksik=$(comm -23 "$IS/a_y" "$IS/a_c" | wc -l)
    [ "$ny" -gt 0 ] || sorun "$3 yedekte boş"
    [ "$eksik" -eq 0 ] || sorun "$3: yedekteki $eksik satır canlıda yok"
    echo "[sınama] $3: yedekte $ny, canlıda $nc satır; canlıda olmayan $eksik"
    eval "${4}='{\"yedek\":$ny,\"canli\":$nc,\"eksik\":$eksik}'"
}
anahtar ml_v3/predictions.csv "1 2" "tahmin günlüğü" TAHMIN_JSON
anahtar ml_v3/golge_d.csv "1 2" "gölge sınav kaydı" GOLGE_JSON

# ── 3. Postgres: geçici sunucuya yükle, canlıyla karşılaştır ─────────────────
PG_JSON=null
mkdir -p "$IS/pg" "$IS/sock"; chown postgres:postgres "$IS/pg" "$IS/sock"
if ! su-exec postgres initdb -D "$IS/pg" -U "$PGUSER" --auth=trust -E UTF8 >"$IS/initdb.log" 2>&1; then
    sorun "geçici postgres kurulamadı"
elif ! su-exec postgres pg_ctl -D "$IS/pg" -w -l "$IS/sock/pg.log" \
        -o "-c listen_addresses='' -p $PGP -k $IS/sock" start >/dev/null 2>&1; then
    sorun "geçici postgres başlatılamadı: $(tail -c 200 "$IS/sock/pg.log" 2>/dev/null | tr '\n"\\' '   ')"
else
    gp() { psql -h "$IS/sock" -p "$PGP" -U "$PGUSER" -X -q "$@"; }
    gp -d postgres -c "CREATE DATABASE sinama" >/dev/null
    if ! gunzip -c "$Y/postgres.sql.gz" | gp -d sinama -v ON_ERROR_STOP=1 >/dev/null 2>"$IS/yukle.err"; then
        sorun "postgres dökümü yüklenemedi: $(head -c 200 "$IS/yukle.err" | tr '\n"\\' '   ')"
    else
        SQL_T="select tablename from pg_tables where schemaname='public' order by 1"
        gp -d sinama -Atc "$SQL_T" > "$IS/t_y"
        psql -X -Atc "$SQL_T" > "$IS/t_c" 2>/dev/null || sorun "canlı veritabanına bağlanılamadı"
        for t in $(comm -13 "$IS/t_y" "$IS/t_c"); do sorun "postgres: tablo yedekte yok: $t"; done
        tablo=0; satir=0; csatir=0
        while read -r t; do
            r=$(gp -d sinama -Atc "select count(*) from public.\"$t\"")
            l=$(psql -X -Atc "select count(*) from public.\"$t\"" 2>/dev/null || echo 0)
            tablo=$((tablo + 1)); satir=$((satir + r)); csatir=$((csatir + l))
            [ "$r" -eq 0 ] && [ "$l" -gt 0 ] && uyari "postgres: $t yedekte boş, canlıda $l satır"
            echo "[sınama]   $t: yedek $r · canlı $l"
        done < "$IS/t_y"
        [ "$satir" -gt 0 ] || sorun "postgres yedeği boş"
        echo "[sınama] postgres: $tablo tablo, $satir satır geri yüklendi (canlı $csatir)"
        PG_JSON="{\"tablo\":$tablo,\"satir\":$satir,\"canli_satir\":$csatir}"
    fi
fi

# ── Kayıt ────────────────────────────────────────────────────────────────────
jliste() {  # satır başına bir ileti → JSON dizi
    awk 'BEGIN{printf "["} {gsub(/["\\]/,""); printf "%s\"%s\"", (NR>1?",":""), $0} END{printf "]"}' "$1"
}
if [ -s "$IS/sorunlar" ]; then sonuc=KALDI; else sonuc=GECTI; fi
sure=$(( $(date +%s) - basla ))
printf '{"zaman":"%s","yedek":"%s","yedek_saat":"%s","sonuc":"%s","sure_sn":%s,"oracle":%s,"tefas":%s,"tahmin_gunlugu":%s,"golge":%s,"postgres":%s,"sorunlar":%s,"uyarilar":%s}\n' \
    "$(date '+%F %T')" "$gun" "$(cat "$Y/TAMAM")" "$sonuc" "$sure" \
    "$ORACLE_JSON" "$TEFAS_JSON" "$TAHMIN_JSON" "$GOLGE_JSON" "$PG_JSON" \
    "$(jliste "$IS/sorunlar")" "$(jliste "$IS/uyarilar")" >> "$KAYIT"
echo "[sınama] $(date '+%F %T') bitti: $sonuc (${sure} sn) → $KAYIT"
[ "$sonuc" = GECTI ] && exit 0
exit 1
