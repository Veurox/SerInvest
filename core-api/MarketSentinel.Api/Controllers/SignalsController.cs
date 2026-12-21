using MarketSentinel.Api.Data;
using MarketSentinel.Api.Models;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using StackExchange.Redis;
using System.Text.Json;

namespace MarketSentinel.Api.Controllers
{
    [ApiController]
    [Route("api/[controller]")]
    public class SignalsController : ControllerBase
    {
        private readonly MarketDbContext _context;
        private readonly IDatabase _redis;
        private readonly ILogger<SignalsController> _logger;

        public SignalsController(MarketDbContext context, IConnectionMultiplexer redis, ILogger<SignalsController> logger)
        {
            _context = context;
            _redis = redis.GetDatabase();
            _logger = logger;
        }

        [HttpGet("{asset}")]
        public async Task<IActionResult> GetSignals(string asset, [FromQuery] int limit = 20)
        {
            try
            {
                var cacheKey = $"signals:{asset.ToLower()}";
                try
                {
                    var cached = await _redis.StringGetAsync(cacheKey);
                    if (!cached.IsNull)
                        return Ok(JsonSerializer.Deserialize<List<MarketSignal>>(cached!));
                }
                catch { /* Redis hatasında DB'ye devam et */ }

                var signals = await _context.MarketSignals
                    .Where(s => s.Entity.ToLower() == asset.ToLower())
                    .OrderByDescending(s => s.CreatedAt)
                    .Take(Math.Min(limit, 100))
                    .ToListAsync();

                if (signals.Count > 0)
                {
                    try { await _redis.StringSetAsync(cacheKey, JsonSerializer.Serialize(signals), TimeSpan.FromMinutes(2)); }
                    catch { }
                }

                return Ok(signals);
            }
            catch (Exception ex)
            {
                _logger.LogError(ex, "Sinyal sorgulama hatası: {Asset}", asset);
                return StatusCode(500, new { message = "Sunucu hatası", error = ex.Message });
            }
        }

        [HttpGet("latest")]
        public async Task<IActionResult> GetLatestSignals([FromQuery] int limit = 30)
        {
            try
            {
                var signals = await _context.MarketSignals
                    .OrderByDescending(s => s.CreatedAt)
                    .Take(Math.Min(limit, 200))
                    .ToListAsync();

                return Ok(signals);
            }
            catch (Exception ex)
            {
                _logger.LogError(ex, "Son sinyaller sorgulanırken hata");
                return StatusCode(500, new { message = "Sunucu hatası", error = ex.Message });
            }
        }

        /// <summary>
        /// Borsa haberlerinin tonu — TEK KAYNAK (Bugün, Sembol, piyasa yorumu).
        /// Yalnız BIST-100 ve BIST şirketleriyle ilgili haberler sayılır; hiçbir
        /// varlıkla eşleşmeyen "GLOBAL" kutusu (hava durumu, magazin, adliye)
        /// dahil DEĞİLDİR. Başka kaynaktan tekrar gelen haber (yenilik &lt; 0,5)
        /// ikinci kez sayılmaz. Puan bir SAYIMDIR: 50 + 50·(olumlu−olumsuz)/toplam.
        /// 21.12.2026'ya kadar puanın yarısı 681 alakasız haberden, yarısı 4
        /// başlıktan geliyordu.
        /// </summary>
        [HttpGet("tone")]
        public async Task<IActionResult> GetTone([FromQuery] int hours = 48)
        {
            const int enAz = 10;   // bunun altında tek başlık puanı 5+ oynatır
            hours = Math.Clamp(hours, 1, 168);
            var since = DateTime.UtcNow.AddHours(-hours);

            var sayim = await _context.MarketSignals
                .Where(s => s.CreatedAt >= since && s.Novelty >= 0.5
                            && (s.AssetType == "BIST" || s.Entity == "BIST100"))
                .GroupBy(s => s.SentimentLabel)
                .Select(g => new { g.Key, N = g.Count() })
                .ToDictionaryAsync(x => x.Key, x => x.N);

            var olumlu = sayim.GetValueOrDefault("BULLISH");
            var olumsuz = sayim.GetValueOrDefault("BEARISH");
            var toplam = sayim.Values.Sum();
            int? puan = toplam < enAz ? null
                : (int)Math.Round(50 + 50.0 * (olumlu - olumsuz) / toplam, MidpointRounding.AwayFromZero);
            var etiket = puan switch
            {
                null  => "yeterli haber yok",
                <= 35 => "Olumsuz",
                <= 45 => "Biraz olumsuz",
                <= 54 => "Dengeli",
                <= 64 => "Biraz olumlu",
                _     => "Olumlu",
            };
            return Ok(new { hours, puan, etiket, toplam, olumlu, olumsuz, yansiz = toplam - olumlu - olumsuz });
        }

        /// <summary>
        /// Son N saatteki haberleri her sembol için aggregate eder.
        /// Oracle bu endpoint'i kullanır — eski "limit=100" yöntemi global haberlerle
        /// dolup BIST haberlerini pencereden atıyordu. Burada zaman penceresi sabit.
        /// Her sembol için: zaman-decay ağırlıklı sentiment + sayım + son haber zamanı.
        /// </summary>
        [HttpGet("aggregate")]
        public async Task<IActionResult> GetAggregatedSentiment([FromQuery] int hours = 48)
        {
            try
            {
                hours = Math.Clamp(hours, 1, 168); // 1 saat - 1 hafta arası
                var since = DateTime.UtcNow.AddHours(-hours);

                var rows = await _context.MarketSignals
                    .Where(s => s.CreatedAt >= since)
                    .Select(s => new
                    {
                        s.Entity,
                        s.AssetType,
                        s.SentimentScore,
                        s.IsGeopolitical,
                        s.CreatedAt,
                        // Faz 3 (ml v4): meta-labeling özellikleri
                        s.EventType,
                        s.Novelty,
                    })
                    .ToListAsync();

                var now = DateTime.UtcNow;
                // Yön ipucu olan olay tipleri (analyst-engine EVENT_PATTERNS ile hizalı)
                var positiveEvents = new HashSet<string> { "TEMETTU", "GERI_ALIM", "SOZLESME", "YATIRIM" };
                var negativeEvents = new HashSet<string> { "CEZA_SORUSTURMA", "JEOPOLITIK" };

                var grouped = rows
                    .GroupBy(r => r.Entity)
                    .Select(g =>
                    {
                        // Zaman-decay: yeni haber daha ağır. weight = exp(-Δsaat / 24),
                        // yani 24 saatte 1/e'ye iner (yarılanma ≈ 16,6 saat).
                        var items = g.Select(r =>
                        {
                            var hoursAgo = (now - r.CreatedAt).TotalHours;
                            var w = Math.Exp(-hoursAgo / 24.0);
                            return new { r.SentimentScore, r.IsGeopolitical, Weight = w, r.CreatedAt,
                                         r.EventType, r.Novelty };
                        }).ToList();

                        var totalW = items.Sum(i => i.Weight);
                        var avg    = totalW > 0 ? items.Sum(i => i.SentimentScore * i.Weight) / totalW : 0.0;
                        var geoCt  = items.Count(i => i.IsGeopolitical);
                        var latest = items.Max(i => i.CreatedAt);

                        // Faz 3: yenilik-ağırlıklı sentiment (tekrar haber şişirmesin) +
                        // yön ipuçlu olay sayaçları + ortalama yenilik
                        var totalWN = items.Sum(i => i.Weight * i.Novelty);
                        var avgNov  = totalWN > 0
                            ? items.Sum(i => i.SentimentScore * i.Weight * i.Novelty) / totalWN
                            : 0.0;
                        var meanNovelty = items.Count > 0 ? items.Average(i => i.Novelty) : 1.0;
                        var posEv = items.Count(i => positiveEvents.Contains(i.EventType));
                        var negEv = items.Count(i => negativeEvents.Contains(i.EventType));

                        return new
                        {
                            entity      = g.Key,
                            assetType   = g.First().AssetType,
                            score       = Math.Round(avg, 4),
                            count       = items.Count,
                            geoCount    = geoCt,
                            latestAt    = latest,
                            hoursWindow = hours,
                            // Faz 3 alanları
                            noveltyScore  = Math.Round(avgNov, 4),   // yenilik×decay ağırlıklı sentiment
                            meanNovelty   = Math.Round(meanNovelty, 4),
                            positiveEvents = posEv,
                            negativeEvents = negEv,
                        };
                    })
                    .OrderByDescending(g => g.count)
                    .ToList();

                return Ok(grouped);
            }
            catch (Exception ex)
            {
                _logger.LogError(ex, "Aggregate sentiment sorgulanırken hata");
                return StatusCode(500, new { message = "Sunucu hatası", error = ex.Message });
            }
        }
    }
}
