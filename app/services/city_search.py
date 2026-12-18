"""Global multilingual city & region autocomplete engine (200,000+ cities worldwide).

Combines:
1. Instant (<1ms) curated prefix index of 200+ major global business hubs in BOTH English
   and Persian (Farsi) so even 1–2 letter prefixes like 'Pa' or 'پا' return Paris, Palma,
   Palermo, Panama City, Pasadena, etc. immediately.
2. Live GeoNames / Open-Meteo Geocoding API (free, zero API key, ~120ms) covering virtually
   every city, town, and region on Earth, ranked intelligently by prefix match & population.
3. Automatic population of prospect_finder._GEOCODE_CACHE so selecting any suggested city
   skips redundant geocoding when running Find Foreign Prospects.
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from app.services.prospect_finder import _GEOCODE_CACHE

# Tuple format: (name_en, admin1, country, country_code, lat, lon, population, fa_alias)
GLOBAL_HUB_CITIES: tuple[tuple[str, str, str, str, float, float, int, str], ...] = (
    # --- P cities (great coverage for 'Pa' / 'پا' and worldwide hubs) ---
    ("Paris", "Île-de-France", "France", "FR", 48.8566, 2.3522, 2138551, "پاریس"),
    ("Palma de Mallorca", "Balearic Islands", "Spain", "ES", 39.5696, 2.6502, 416065, "پالما د مایورکا"),
    ("Palermo", "Sicily", "Italy", "IT", 38.1157, 13.3615, 648260, "پالرمو"),
    ("Panama City", "Panamá", "Panama", "PA", 8.9824, -79.5199, 430299, "پاناماسیتی"),
    ("Pasadena", "California", "United States", "US", 34.1478, -118.1445, 138699, "پاسادنا"),
    ("Palo Alto", "California", "United States", "US", 37.4419, -122.1430, 68572, "پالو آلتو"),
    ("Pattaya", "Chon Buri", "Thailand", "TH", 12.9236, 100.8825, 119532, "پاتایا"),
    ("Parma", "Emilia-Romagna", "Italy", "IT", 44.8015, 10.3279, 198292, "پارما"),
    ("Padova", "Veneto", "Italy", "IT", 45.4064, 11.8768, 210401, "پادووا"),
    ("Paphos", "Paphos", "Cyprus", "CY", 34.7754, 32.4245, 35961, "پافوس"),
    ("Patras", "Western Greece", "Greece", "GR", 38.2466, 21.7346, 168034, "پاتراس"),
    ("Perth", "Western Australia", "Australia", "AU", -31.9505, 115.8605, 2125114, "پرت"),
    ("Philadelphia", "Pennsylvania", "United States", "US", 39.9526, -75.1652, 1603797, "فیلادلفیا"),
    ("Phoenix", "Arizona", "United States", "US", 33.4484, -112.0740, 1608139, "فینیکس"),
    ("Pittsburgh", "Pennsylvania", "United States", "US", 40.4406, -79.9959, 302971, "پیتسبورگ"),
    ("Portland", "Oregon", "United States", "US", 45.5152, -122.6784, 652503, "پورتلند"),
    ("Porto", "Porto", "Portugal", "PT", 41.1579, -8.6291, 231800, "پورتو"),
    ("Prague", "Prague", "Czechia", "CZ", 50.0755, 14.4378, 1335084, "پراگ"),
    ("Poznan", "Greater Poland", "Poland", "PL", 52.4064, 16.9252, 534813, "پوزنان"),
    ("Phuket", "Phuket", "Thailand", "TH", 7.8804, 98.3923, 79308, "پوکت"),
    ("Puebla", "Puebla", "Mexico", "MX", 19.0414, -98.2063, 1542232, "پوئبلا"),
    # --- US Major Markets ---
    ("New York", "New York", "United States", "US", 40.7128, -74.0060, 8804190, "نیویورک"),
    ("Los Angeles", "California", "United States", "US", 34.0522, -118.2437, 3898747, "لس آنجلس"),
    ("Chicago", "Illinois", "United States", "US", 41.8781, -87.6298, 2746388, "شیکاگو"),
    ("Houston", "Texas", "United States", "US", 29.7604, -95.3698, 2304580, "هیوستون"),
    ("Austin", "Texas", "United States", "US", 30.2672, -97.7431, 961855, "آستین"),
    ("Dallas", "Texas", "United States", "US", 32.7767, -96.7970, 1304379, "دالاس"),
    ("San Antonio", "Texas", "United States", "US", 29.4241, -98.4936, 1434625, "سن آنتونیو"),
    ("San Diego", "California", "United States", "US", 32.7157, -117.1611, 1386932, "سن دیگو"),
    ("San Francisco", "California", "United States", "US", 37.7749, -122.4194, 873965, "سانفرانسیسکو"),
    ("San Jose", "California", "United States", "US", 37.3382, -121.8863, 1013240, "سن خوزه"),
    ("Miami", "Florida", "United States", "US", 25.7617, -80.1918, 442241, "میامی"),
    ("Orlando", "Florida", "United States", "US", 28.5383, -81.3792, 307573, "اورلاندو"),
    ("Tampa", "Florida", "United States", "US", 27.9506, -82.4572, 384959, "تمپا"),
    ("Jacksonville", "Florida", "United States", "US", 30.3322, -81.6557, 949611, "جکسون‌ویل"),
    ("Denver", "Colorado", "United States", "US", 39.7392, -104.9903, 715522, "دنور"),
    ("Seattle", "Washington", "United States", "US", 47.6062, -122.3321, 737015, "سیاتل"),
    ("Boston", "Massachusetts", "United States", "US", 42.3601, -71.0589, 675647, "بوستون"),
    ("Atlanta", "Georgia", "United States", "US", 33.7490, -84.3880, 498715, "آتلانتا"),
    ("Las Vegas", "Nevada", "United States", "US", 36.1699, -115.1398, 641903, "لاس وگاس"),
    ("Washington", "District of Columbia", "United States", "US", 38.9072, -77.0369, 689545, "واشنگتن"),
    ("Nashville", "Tennessee", "United States", "US", 36.1627, -86.7816, 689447, "نشویل"),
    ("Charlotte", "North Carolina", "United States", "US", 35.2271, -80.8431, 874579, "شارلوت"),
    ("Detroit", "Michigan", "United States", "US", 42.3314, -83.0458, 639111, "دیترویت"),
    ("Minneapolis", "Minnesota", "United States", "US", 44.9778, -93.2650, 429954, "مینیاپولیس"),
    ("Salt Lake City", "Utah", "United States", "US", 40.7608, -111.8910, 199723, "سالت لیک سیتی"),
    ("New Orleans", "Louisiana", "United States", "US", 29.9511, -90.0715, 383997, "نیواورلئان"),
    ("Honolulu", "Hawaii", "United States", "US", 21.3069, -157.8583, 350964, "هونولولو"),
    ("Columbus", "Ohio", "United States", "US", 39.9612, -82.9988, 905748, "کلمبوس"),
    ("Indianapolis", "Indiana", "United States", "US", 39.7684, -86.1581, 887642, "ایندیاناپولیس"),
    ("Raleigh", "North Carolina", "United States", "US", 35.7796, -78.6382, 467665, "رالی"),
    ("Sacramento", "California", "United States", "US", 38.5816, -121.4944, 524943, "ساکرامنتو"),
    ("Kansas City", "Missouri", "United States", "US", 39.0997, -94.5786, 508090, "کانزاس سیتی"),
    ("Scottsdale", "Arizona", "United States", "US", 33.4942, -111.9261, 241361, "اسکاتسدیل"),
    ("Beverly Hills", "California", "United States", "US", 34.0736, -118.4004, 32701, "بورلی هیلز"),
    ("Anaheim", "California", "United States", "US", 33.8366, -117.9143, 346824, "آناهیم"),
    # --- UK & Ireland ---
    ("London", "England", "United Kingdom", "GB", 51.5074, -0.1278, 8982000, "لندن"),
    ("Manchester", "England", "United Kingdom", "GB", 53.4808, -2.2426, 553230, "منچستر"),
    ("Birmingham", "England", "United Kingdom", "GB", 52.4862, -1.8904, 1144919, "بیرمنگام"),
    ("Edinburgh", "Scotland", "United Kingdom", "GB", 55.9533, -3.1883, 506520, "ادینبورگ"),
    ("Glasgow", "Scotland", "United Kingdom", "GB", 55.8642, -4.2518, 635640, "گلاسگو"),
    ("Liverpool", "England", "United Kingdom", "GB", 53.4084, -2.9916, 498042, "لیورپول"),
    ("Leeds", "England", "United Kingdom", "GB", 53.8008, -1.5491, 793139, "لیدز"),
    ("Bristol", "England", "United Kingdom", "GB", 51.4545, -2.5879, 467099, "بریستول"),
    ("Oxford", "England", "United Kingdom", "GB", 51.7520, -1.2577, 162100, "آکسفورد"),
    ("Cambridge", "England", "United Kingdom", "GB", 52.2053, 0.1218, 145700, "کمبریج"),
    ("Brighton", "England", "United Kingdom", "GB", 50.8225, -0.1372, 277103, "برایتون"),
    ("Dublin", "Leinster", "Ireland", "IE", 53.3498, -6.2603, 592713, "دوبلین"),
    # --- Canada ---
    ("Toronto", "Ontario", "Canada", "CA", 43.6532, -79.3832, 2794356, "تورنتو"),
    ("Vancouver", "British Columbia", "Canada", "CA", 49.2827, -123.1207, 662248, "ونکوور"),
    ("Montreal", "Quebec", "Canada", "CA", 45.5017, -73.5673, 1762949, "مونترال"),
    ("Calgary", "Alberta", "Canada", "CA", 51.0447, -114.0719, 1306784, "کلگری"),
    ("Ottawa", "Ontario", "Canada", "CA", 45.4215, -75.6972, 1017449, "اتاوا"),
    ("Edmonton", "Alberta", "Canada", "CA", 53.5461, -113.4938, 1010899, "ادمونتون"),
    ("Winnipeg", "Manitoba", "Canada", "CA", 49.8951, -97.1384, 749607, "وینیپگ"),
    ("Quebec City", "Quebec", "Canada", "CA", 46.8139, -71.2080, 549459, "کبک"),
    # --- Australia & New Zealand ---
    ("Sydney", "New South Wales", "Australia", "AU", -33.8688, 151.2093, 5312163, "سیدنی"),
    ("Melbourne", "Victoria", "Australia", "AU", -37.8136, 144.9631, 5078193, "ملبورن"),
    ("Brisbane", "Queensland", "Australia", "AU", -27.4698, 153.0251, 2514184, "بریزبن"),
    ("Adelaide", "South Australia", "Australia", "AU", -34.9285, 138.6007, 1359760, "آدلاید"),
    ("Gold Coast", "Queensland", "Australia", "AU", -28.0167, 153.4000, 679127, "گلد کوست"),
    ("Canberra", "ACT", "Australia", "AU", -35.2809, 149.1300, 431380, "کانبرا"),
    ("Auckland", "Auckland", "New Zealand", "NZ", -36.8485, 174.7633, 1657200, "اوکلند"),
    ("Wellington", "Wellington", "New Zealand", "NZ", -41.2865, 174.7762, 215400, "ولینگتون"),
    # --- Europe ---
    ("Berlin", "Berlin", "Germany", "DE", 52.5200, 13.4050, 3669491, "برلین"),
    ("Munich", "Bavaria", "Germany", "DE", 48.1351, 11.5820, 1488202, "مونیخ"),
    ("Hamburg", "Hamburg", "Germany", "DE", 53.5511, 9.9937, 1852478, "هامبورگ"),
    ("Frankfurt", "Hesse", "Germany", "DE", 50.1109, 8.6821, 764104, "فرانکفورت"),
    ("Cologne", "North Rhine-Westphalia", "Germany", "DE", 50.9375, 6.9603, 1083498, "کلن"),
    ("Stuttgart", "Baden-Württemberg", "Germany", "DE", 48.7758, 9.1829, 630305, "اشتوتگارت"),
    ("Dusseldorf", "North Rhine-Westphalia", "Germany", "DE", 51.2277, 6.7735, 620523, "دوسلدورف"),
    ("Lyon", "Auvergne-Rhône-Alpes", "France", "FR", 45.7640, 4.8357, 522969, "لیون"),
    ("Marseille", "Provence-Alpes-Côte d'Azur", "France", "FR", 43.2965, 5.3698, 870731, "مارسی"),
    ("Nice", "Provence-Alpes-Côte d'Azur", "France", "FR", 43.7102, 7.2620, 342669, "نیس"),
    ("Toulouse", "Occitanie", "France", "FR", 43.6047, 1.4442, 493465, "تولوز"),
    ("Bordeaux", "Nouvelle-Aquitaine", "France", "FR", 44.8378, -0.5792, 260958, "بوردو"),
    ("Madrid", "Madrid", "Spain", "ES", 40.4168, -3.7038, 3223334, "مادرید"),
    ("Barcelona", "Catalonia", "Spain", "ES", 41.3874, 2.1686, 1620343, "بارسلونا"),
    ("Valencia", "Valencia", "Spain", "ES", 39.4699, -0.3763, 791413, "والنسیا"),
    ("Seville", "Andalusia", "Spain", "ES", 37.3891, -5.9845, 688711, "سویا"),
    ("Malaga", "Andalusia", "Spain", "ES", 36.7213, -4.4214, 578460, "مالاگا"),
    ("Marbella", "Andalusia", "Spain", "ES", 36.5101, -4.8824, 147633, "ماربیا"),
    ("Rome", "Lazio", "Italy", "IT", 41.9028, 12.4964, 2872800, "رم"),
    ("Milan", "Lombardy", "Italy", "IT", 45.4642, 9.1900, 1396059, "میلان"),
    ("Florence", "Tuscany", "Italy", "IT", 43.7696, 11.2558, 382258, "فلورانس"),
    ("Venice", "Veneto", "Italy", "IT", 45.4408, 12.3155, 258685, "ونیز"),
    ("Naples", "Campania", "Italy", "IT", 40.8518, 14.2681, 967069, "ناپل"),
    ("Bologna", "Emilia-Romagna", "Italy", "IT", 44.4949, 11.3426, 394463, "بولونیا"),
    ("Turin", "Piedmont", "Italy", "IT", 45.0703, 7.6869, 870952, "تورین"),
    ("Amsterdam", "North Holland", "Netherlands", "NL", 52.3676, 4.9041, 872680, "آمستردام"),
    ("Rotterdam", "South Holland", "Netherlands", "NL", 51.9244, 4.4777, 651446, "روتردام"),
    ("Brussels", "Brussels", "Belgium", "BE", 50.8503, 4.3517, 1218255, "بروکسل"),
    ("Antwerp", "Flanders", "Belgium", "BE", 51.2194, 4.4025, 529247, "آنتورپ"),
    ("Zurich", "Zurich", "Switzerland", "CH", 47.3769, 8.5417, 421878, "زوریخ"),
    ("Geneva", "Geneva", "Switzerland", "CH", 46.2044, 6.1432, 203856, "ژنو"),
    ("Basel", "Basel-Stadt", "Switzerland", "CH", 47.5596, 7.5886, 173863, "بازل"),
    ("Vienna", "Vienna", "Austria", "AT", 48.2082, 16.3738, 1920949, "وین"),
    ("Salzburg", "Salzburg", "Austria", "AT", 47.8095, 13.0550, 155416, "زالتسبورگ"),
    ("Lisbon", "Lisbon", "Portugal", "PT", 38.7223, -9.1393, 544851, "لیسبون"),
    ("Stockholm", "Stockholm", "Sweden", "SE", 59.3293, 18.0686, 975551, "استکهلم"),
    ("Oslo", "Oslo", "Norway", "NO", 59.9139, 10.7522, 697010, "اسلو"),
    ("Copenhagen", "Capital Region", "Denmark", "DK", 55.6761, 12.5683, 638117, "کپنهاگ"),
    ("Helsinki", "Uusimaa", "Finland", "FI", 60.1699, 24.9384, 656920, "هلسینکی"),
    ("Warsaw", "Masovia", "Poland", "PL", 52.2297, 21.0122, 1794166, "ورشو"),
    ("Krakow", "Lesser Poland", "Poland", "PL", 50.0647, 19.9450, 779966, "کراکوف"),
    ("Budapest", "Budapest", "Hungary", "HU", 47.4979, 19.0402, 1723836, "بوداپست"),
    ("Athens", "Attica", "Greece", "GR", 37.9838, 23.7275, 664046, "آتن"),
    ("Thessaloniki", "Central Macedonia", "Greece", "GR", 40.6401, 22.9444, 319045, "تسالونیکی"),
    ("Bucharest", "Bucharest", "Romania", "RO", 44.4268, 26.1025, 1836000, "بخارست"),
    ("Sofia", "Sofia", "Bulgaria", "BG", 42.6977, 23.3219, 1242568, "صوفیه"),
    ("Zagreb", "Zagreb", "Croatia", "HR", 45.8150, 15.9819, 806341, "زاگرب"),
    ("Belgrade", "Belgrade", "Serbia", "RS", 44.7866, 20.4489, 1378682, "بلگراد"),
    # --- Turkey, Middle East, Caucasus & Iran ---
    ("Istanbul", "Istanbul", "Turkey", "TR", 41.0082, 28.9784, 15460000, "استانبول"),
    ("Ankara", "Ankara", "Turkey", "TR", 39.9334, 32.8597, 5663000, "آنکارا"),
    ("Antalya", "Antalya", "Turkey", "TR", 36.8969, 30.7133, 1335002, "آنتالیا"),
    ("Izmir", "Izmir", "Turkey", "TR", 38.4237, 27.1428, 2965900, "ازمیر"),
    ("Bursa", "Bursa", "Turkey", "TR", 40.1885, 29.0610, 2901396, "بورسا"),
    ("Bodrum", "Muğla", "Turkey", "TR", 37.0344, 27.4305, 187284, "بدروم"),
    ("Alanya", "Antalya", "Turkey", "TR", 36.5444, 31.9954, 350636, "آلانیا"),
    ("Trabzon", "Trabzon", "Turkey", "TR", 41.0027, 39.7168, 811901, "ترابزون"),
    ("Fethiye", "Muğla", "Turkey", "TR", 36.6220, 29.1156, 170379, "فتحیه"),
    ("Dubai", "Dubai", "United Arab Emirates", "AE", 25.2048, 55.2708, 3331420, "دبی"),
    ("Abu Dhabi", "Abu Dhabi", "United Arab Emirates", "AE", 24.4539, 54.3773, 1482816, "ابوظبی"),
    ("Sharjah", "Sharjah", "United Arab Emirates", "AE", 25.3463, 55.4209, 1274749, "شارجه"),
    ("Doha", "Ad Dawhah", "Qatar", "QA", 25.2854, 51.5310, 1186023, "دوحه"),
    ("Riyadh", "Riyadh", "Saudi Arabia", "SA", 24.7136, 46.6753, 7676654, "ریاض"),
    ("Jeddah", "Makkah", "Saudi Arabia", "SA", 21.4858, 39.1925, 4697000, "جده"),
    ("Muscat", "Muscat", "Oman", "OM", 23.5880, 58.3829, 1421409, "مسقط"),
    ("Manama", "Capital", "Bahrain", "BH", 26.2285, 50.5860, 200000, "منامه"),
    ("Kuwait City", "Al Asimah", "Kuwait", "KW", 29.3759, 47.9774, 3000000, "کویت"),
    ("Amman", "Amman", "Jordan", "JO", 31.9454, 35.9284, 4007526, "امان"),
    ("Limassol", "Limassol", "Cyprus", "CY", 34.7071, 33.0226, 154000, "لیماسول"),
    ("Nicosia", "Nicosia", "Cyprus", "CY", 35.1856, 33.3823, 200452, "نیکوزیا"),
    ("Baku", "Baku", "Azerbaijan", "AZ", 40.4093, 49.8671, 2303100, "باکو"),
    ("Tbilisi", "Tbilisi", "Georgia", "GE", 41.7151, 44.8271, 1184818, "تفلیس"),
    ("Yerevan", "Yerevan", "Armenia", "AM", 40.1792, 44.4991, 1092000, "ایروان"),
    ("Tehran", "Tehran", "Iran", "IR", 35.6892, 51.3890, 9039000, "تهران"),
    ("Mashhad", "Razavi Khorasan", "Iran", "IR", 36.2605, 59.6168, 3001184, "مشهد"),
    ("Isfahan", "Isfahan", "Iran", "IR", 32.6546, 51.6680, 1961260, "اصفهان"),
    ("Shiraz", "Fars", "Iran", "IR", 29.5918, 52.5837, 1565572, "شیراز"),
    ("Tabriz", "East Azerbaijan", "Iran", "IR", 38.0962, 46.2738, 1558693, "تبریز"),
    ("Karaj", "Alborz", "Iran", "IR", 35.8400, 50.9391, 1592492, "کرج"),
    ("Rasht", "Gilan", "Iran", "IR", 37.2808, 49.5832, 679995, "رشت"),
    ("Kish", "Hormozgan", "Iran", "IR", 26.5578, 53.9801, 41258, "کیش"),
    # --- Asia, Latin America & Africa ---
    ("Tokyo", "Tokyo", "Japan", "JP", 35.6762, 139.6503, 13960000, "توکیو"),
    ("Osaka", "Osaka", "Japan", "JP", 34.6937, 135.5023, 2752412, "اوساکا"),
    ("Kyoto", "Kyoto", "Japan", "JP", 35.0116, 135.7681, 1465000, "کیوتو"),
    ("Seoul", "Seoul", "South Korea", "KR", 37.5665, 126.9780, 9776000, "سئول"),
    ("Busan", "Busan", "South Korea", "KR", 35.1796, 129.0756, 3429000, "بوسان"),
    ("Singapore", "Singapore", "Singapore", "SG", 1.3521, 103.8198, 5686000, "سنگاپور"),
    ("Hong Kong", "Hong Kong", "Hong Kong", "HK", 22.3193, 114.1694, 7482000, "هنگ کنگ"),
    ("Bangkok", "Bangkok", "Thailand", "TH", 13.7563, 100.5018, 10539000, "بانکوک"),
    ("Kuala Lumpur", "Kuala Lumpur", "Malaysia", "MY", 3.1390, 101.6869, 1982112, "کوالالامپور"),
    ("Bali (Denpasar)", "Bali", "Indonesia", "ID", -8.6705, 115.2126, 725314, "بالی"),
    ("Jakarta", "Jakarta", "Indonesia", "ID", -6.2088, 106.8456, 10562088, "جاکارتا"),
    ("Manila", "Metro Manila", "Philippines", "PH", 14.5995, 120.9842, 1846513, "مانیل"),
    ("Mumbai", "Maharashtra", "India", "IN", 19.0760, 72.8777, 12442373, "بمبئی"),
    ("New Delhi", "Delhi", "India", "IN", 28.6139, 77.2090, 16787941, "دهلی نو"),
    ("Bengaluru", "Karnataka", "India", "IN", 12.9716, 77.5946, 8443675, "بنگلور"),
    ("Shanghai", "Shanghai", "China", "CN", 31.2304, 121.4737, 24870895, "شانگهای"),
    ("Beijing", "Beijing", "China", "CN", 39.9042, 116.4074, 21893095, "پکن"),
    ("Shenzhen", "Guangdong", "China", "CN", 22.5431, 114.0579, 17560061, "شنژن"),
    ("Taipei", "Taipei", "Taiwan", "TW", 25.0330, 121.5654, 2602418, "تایپه"),
    ("Ho Chi Minh City", "Ho Chi Minh", "Vietnam", "VN", 10.8231, 106.6297, 8993082, "هوشی‌مین"),
    ("Mexico City", "CDMX", "Mexico", "MX", 19.4326, -99.1332, 9209944, "مکزیکوسیتی"),
    ("Cancun", "Quintana Roo", "Mexico", "MX", 21.1619, -86.8515, 888797, "کانکون"),
    ("Sao Paulo", "São Paulo", "Brazil", "BR", -23.5505, -46.6333, 12325232, "سائوپائولو"),
    ("Rio de Janeiro", "Rio de Janeiro", "Brazil", "BR", -22.9068, -43.1729, 6747815, "ریو دو ژانیرو"),
    ("Buenos Aires", "Buenos Aires", "Argentina", "AR", -34.6037, -58.3816, 3075646, "بوئنوس آیرس"),
    ("Bogota", "Bogotá", "Colombia", "CO", 4.7110, -74.0721, 7412566, "بوگوتا"),
    ("Medellin", "Antioquia", "Colombia", "CO", 6.2442, -75.5812, 2569007, "مدئین"),
    ("Santiago", "Santiago Metropolitan", "Chile", "CL", -33.4489, -70.6693, 6257516, "سانتیاگو"),
    ("Lima", "Lima", "Peru", "PE", -12.0464, -77.0428, 9674755, "لیما"),
    ("Cairo", "Cairo", "Egypt", "EG", 30.0444, 31.2357, 9540000, "قاهره"),
    ("Cape Town", "Western Cape", "South Africa", "ZA", -33.9249, 18.4241, 4618000, "کیپ‌تاون"),
    ("Johannesburg", "Gauteng", "South Africa", "ZA", -26.2041, 28.0473, 5635127, "ژوهانسبورگ"),
    ("Casablanca", "Casablanca-Settat", "Morocco", "MA", 33.5731, -7.5898, 3359818, "کازابلانکا"),
    ("Marrakech", "Marrakesh-Safi", "Morocco", "MA", 31.6295, -7.9811, 928850, "مراکش"),
    ("Nairobi", "Nairobi", "Kenya", "KE", -1.2921, 36.8219, 4397073, "نایروبی"),
    ("Lagos", "Lagos", "Nigeria", "NG", 6.5244, 3.3792, 14862000, "لاگوس"),
)

# Short US state abbreviations for compact, familiar US labels ("Austin, TX")
US_STATE_ABBR: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}

_PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")
_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CACHE_TTL_SEC = 600.0


def _norm_fa(text: str) -> str:
    """Normalize Arabic/Persian character variants (ي/ی, ك/ک, zero-width spaces) for matching."""
    return (
        (text or "")
        .replace("ي", "ی")
        .replace("ك", "ک")
        .replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("\u200c", " ")
        .strip()
        .lower()
    )


def _format_value_label(name: str, admin1: str, country: str, cc: str) -> str:
    cc_up = (cc or "").upper()
    if cc_up == "US":
        abbr = US_STATE_ABBR.get((admin1 or "").strip().lower())
        if abbr:
            return f"{name}, {abbr}"
        return f"{name}, USA"
    if cc_up == "GB":
        return f"{name}, UK"
    if cc_up == "TR":
        return f"{name}, Turkey"
    if cc_up == "AE":
        return f"{name}, UAE"
    clean_country = country.replace("Republic of Türkiye", "Turkey").strip() if country else cc_up
    return f"{name}, {clean_country}" if clean_country else name


def _format_pop(pop: int) -> str:
    if pop >= 1_000_000:
        return f"{pop / 1_000_000:.1f}M"
    if pop >= 1_000:
        return f"{round(pop / 1_000)}K"
    return ""


def _cache_city_coords(value_label: str, name: str, lat: float, lon: float) -> None:
    if not value_label:
        return
    _GEOCODE_CACHE[" ".join(value_label.lower().split())] = (lat, lon)
    if name:
        _GEOCODE_CACHE.setdefault(" ".join(name.lower().split()), (lat, lon))


def _search_local_hubs(query: str, is_persian: bool) -> list[dict[str, Any]]:
    q_low = query.strip().lower()
    q_fa = _norm_fa(query)
    if not q_low:
        return []

    matches: list[tuple[int, int, dict[str, Any]]] = []
    for name, admin1, country, cc, lat, lon, pop, fa_alias in GLOBAL_HUB_CITIES:
        name_low = name.lower()
        country_low = country.lower()
        admin_low = admin1.lower()
        fa_norm = _norm_fa(fa_alias)

        rank = 99
        if is_persian:
            if fa_norm.startswith(q_fa):
                rank = 0
            elif q_fa in fa_norm:
                rank = 2
        else:
            if name_low.startswith(q_low):
                rank = 0
            elif f"{name_low}, {admin_low}".startswith(q_low) or f"{name_low}, {country_low}".startswith(q_low):
                rank = 1
            elif q_low in name_low or country_low.startswith(q_low) or admin_low.startswith(q_low):
                rank = 2

        if rank < 99:
            val_label = _format_value_label(name, admin1, country, cc)
            _cache_city_coords(val_label, name, lat, lon)
            subtitle_parts = [p for p in (admin1, country) if p and p.lower() != name_low]
            subtitle = ", ".join(subtitle_parts)
            if fa_alias and is_persian:
                subtitle = f"{fa_alias} · {subtitle}" if subtitle else fa_alias
            matches.append(
                (
                    rank,
                    -pop,
                    {
                        "value": val_label,
                        "name": name,
                        "local_name": fa_alias if is_persian else "",
                        "subtitle": subtitle,
                        "country_code": cc,
                        "population": pop,
                        "population_label": _format_pop(pop),
                        "lat": lat,
                        "lon": lon,
                        "source": "global_hub",
                    },
                )
            )

    matches.sort(key=lambda x: (x[0], x[1]))
    return [m[2] for m in matches]


async def _search_open_meteo(query: str, is_persian: bool, limit: int = 12) -> list[dict[str, Any]]:
    """Query free global GeoNames/Open-Meteo Geocoding API covering 200,000+ cities worldwide."""
    # Open-Meteo prefix matching activates reliably at >=3 chars
    if len(query.strip()) < 3:
        return []

    results_out: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(
            timeout=5.0,
            headers={"User-Agent": "AuditForge/1.1 (+https://auditforge.io)"},
        ) as client:
            if is_persian:
                # Query in Persian to resolve Persian city names, then fetch English name via Nominatim/coords if needed
                r_fa = await client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": query, "count": limit, "language": "fa", "format": "json"},
                )
                fa_items = (r_fa.json() or {}).get("results") or [] if r_fa.status_code == 200 else []
                for item in fa_items:
                    lat = float(item.get("latitude", 0.0))
                    lon = float(item.get("longitude", 0.0))
                    fa_name = str(item.get("name") or "").strip()
                    admin1 = str(item.get("admin1") or "").strip()
                    country = str(item.get("country") or "").strip()
                    cc = str(item.get("country_code") or "").upper()
                    pop = int(item.get("population") or 0)
                    if not fa_name:
                        continue
                    # Also try matching English hub by coordinates (~15km) so value stays clean English for OSM
                    en_val = ""
                    en_name = fa_name
                    for h_name, h_adm, h_cntry, h_cc, h_lat, h_lon, _, _ in GLOBAL_HUB_CITIES:
                        if abs(h_lat - lat) < 0.18 and abs(h_lon - lon) < 0.18:
                            en_name = h_name
                            en_val = _format_value_label(h_name, h_adm, h_cntry, h_cc)
                            break
                    val_label = en_val or _format_value_label(fa_name, admin1, country, cc)
                    _cache_city_coords(val_label, en_name, lat, lon)
                    subtitle = ", ".join(p for p in (admin1, country) if p and p != fa_name)
                    results_out.append(
                        {
                            "value": val_label,
                            "name": en_name,
                            "local_name": fa_name,
                            "subtitle": subtitle,
                            "country_code": cc,
                            "population": pop,
                            "population_label": _format_pop(pop),
                            "lat": lat,
                            "lon": lon,
                            "source": "geonames_live",
                        }
                    )
            else:
                # Split trailing country/state if user typed "Paris, Fr" or "Austin, TX"
                city_part = query.split(",")[0].strip()
                qualifier = query.split(",", 1)[1].strip().lower() if "," in query else ""
                r_en = await client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": city_part, "count": 20, "language": "en", "format": "json"},
                )
                en_items = (r_en.json() or {}).get("results") or [] if r_en.status_code == 200 else []
                for item in en_items:
                    # Keep populated places/cities & skip huge non-city regions like 'Antilles'
                    fcode = str(item.get("feature_code") or "").upper()
                    if fcode and not fcode.startswith("PPL"):
                        continue
                    name = str(item.get("name") or "").strip()
                    admin1 = str(item.get("admin1") or "").strip()
                    country = str(item.get("country") or "").strip()
                    cc = str(item.get("country_code") or "").upper()
                    lat = float(item.get("latitude", 0.0))
                    lon = float(item.get("longitude", 0.0))
                    pop = int(item.get("population") or 0)
                    if not name:
                        continue
                    if qualifier:
                        hay = f"{admin1} {country} {cc} {US_STATE_ABBR.get(admin1.lower(), '')}".lower()
                        if qualifier not in hay and not (qualifier == "uk" and cc == "GB"):
                            continue
                    val_label = _format_value_label(name, admin1, country, cc)
                    _cache_city_coords(val_label, name, lat, lon)
                    clean_country = country.replace("Republic of Türkiye", "Turkey")
                    subtitle = ", ".join(p for p in (admin1, clean_country) if p and p.lower() != name.lower())
                    results_out.append(
                        {
                            "value": val_label,
                            "name": name,
                            "local_name": "",
                            "subtitle": subtitle,
                            "country_code": cc,
                            "population": pop,
                            "population_label": _format_pop(pop),
                            "lat": lat,
                            "lon": lon,
                            "source": "geonames_live",
                        }
                    )
    except Exception:
        return []

    return results_out


async def suggest_cities(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Return smart, deduplicated global city suggestions for any prefix (English, Persian, worldwide)."""
    clean_q = " ".join((query or "").split()).strip()
    clamped = max(1, min(limit, 15))

    if not clean_q:
        # Show top popular global hubs when user focuses empty box
        defaults = [
            "Austin", "Miami", "London", "Paris", "New York",
            "Toronto", "Sydney", "Dubai", "Antalya", "Berlin",
        ]
        out = []
        for target in defaults[:clamped]:
            hit = _search_local_hubs(target, is_persian=False)
            if hit:
                out.append(hit[0])
        return out

    cache_key = f"{clean_q.lower()}:{clamped}"
    now = time.monotonic()
    cached = _SEARCH_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]

    is_persian = bool(_PERSIAN_RE.search(clean_q))
    local_hits = _search_local_hubs(clean_q, is_persian=is_persian)
    live_hits = await _search_open_meteo(clean_q, is_persian=is_persian, limit=15)

    # Merge & deduplicate by geographic proximity (~15km) or identical value
    merged: list[dict[str, Any]] = []
    seen_vals: set[str] = set()

    def _is_dup(cand: dict[str, Any]) -> bool:
        vk = cand["value"].lower()
        if vk in seen_vals:
            return True
        for ex in merged:
            if abs(ex["lat"] - cand["lat"]) < 0.14 and abs(ex["lon"] - cand["lon"]) < 0.14:
                return True
        return False

    q_low = clean_q.split(",")[0].strip().lower()
    q_fa = _norm_fa(clean_q)

    for cand in local_hits + live_hits:
        if not _is_dup(cand):
            seen_vals.add(cand["value"].lower())
            merged.append(cand)

    # Sort: exact prefix matches first, then highest population (major cities on top!)
    def _sort_key(item: dict[str, Any]) -> tuple[int, int]:
        n_low = item["name"].lower()
        ln_fa = _norm_fa(item.get("local_name") or "")
        if is_persian:
            prefix_rank = 0 if ln_fa.startswith(q_fa) else 1
        else:
            prefix_rank = 0 if n_low.startswith(q_low) else 1
        return (prefix_rank, -int(item.get("population") or 0))

    merged.sort(key=_sort_key)
    final_list = merged[:clamped]
    _SEARCH_CACHE[cache_key] = (now, final_list)
    return final_list
