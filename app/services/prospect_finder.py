"""Automated B2B foreign prospect discovery & public contact enrichment engine.

Supports:
- OpenStreetMap (Nominatim + Overpass API): 100% free, zero API keys, real global businesses
- Serper.dev Google Places API (optional via SERPER_API_KEY)
- Google Places API v1 (optional via GOOGLE_PLACES_API_KEY)
- Deterministic curated demo datasets for instant offline preview and testing
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings

USER_AGENT = "AuditForge/1.1 (+https://auditforge.io; hello@auditforge.io)"

EXCLUDED_DOMAINS = {
    "facebook.com",
    "m.facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "youtube.com",
    "tiktok.com",
    "yelp.com",
    "google.com",
    "maps.google.com",
    "tripadvisor.com",
    "yellowpages.com",
    "bbb.org",
    "wikipedia.org",
    "linktr.ee",
    "apple.com",
    "pinterest.com",
    "booking.com",
    "expedia.com",
    "airbnb.com",
    "nhs.uk",
    "gov.uk",
    "usa.gov",
    # Domain parking / for-sale landers
    "sedo.com",
    "sedoparking.com",
    "dan.com",
    "afternic.com",
    "hugedomains.com",
    "bodis.com",
    "parkingcrew.net",
    "parklogic.com",
    "sav.com",
    "buydomains.com",
    "godaddy.com",
    # Global mega-chains (not SMB website redesign buyers)
    "accor.com",
    "marriott.com",
    "hilton.com",
    "ihg.com",
    "hyatt.com",
    "wyndhamhotels.com",
    "radissonhotels.com",
    "fourseasons.com",
    "starbucks.com",
    "mcdonalds.com",
    "kfc.com",
}

_NON_TARGET_TLD_MARKERS = (
    ".gov",
    ".edu",
    ".mil",
    ".gob",
    ".gouv",
    ".bel.tr",
    ".pol.tr",
    ".k12",
)

JUNK_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "domain.com",
    "email.com",
    "sentry.io",
    "sentry-next.wixpress.com",
    "wixpress.com",
    "wix.com",
    "wordpress.org",
    "w3.org",
    "schema.org",
    "googleapis.com",
    "gstatic.com",
    "cloudflare.com",
    "googletagmanager.com",
    "sedo.com",
    "sedoparking.com",
    "accor.com",
    "marriott.com",
    "hilton.com",
    "ihg.com",
    "hyatt.com",
}

EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._+\-])([A-Za-z0-9][A-Za-z0-9._+\-]{0,63}@[A-Za-z0-9.\-]+\.[A-Za-z]{2,12})")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s().\-]{7,18}\d)")


def is_non_target_domain(host: str) -> bool:
    """Reject social platforms, domain parking pages, government/edu sites, and global mega-chains."""
    bare = (host or "").strip().lower().removeprefix("www.")
    if not bare or "." not in bare:
        return True
    for blocked in EXCLUDED_DOMAINS:
        if bare == blocked or bare.endswith("." + blocked):
            return True
    parts = bare.split(".")
    if any(p in ("gov", "edu", "mil", "gob", "gouv") for p in parts[1:]):
        return True
    if any(bare.endswith(m) or (m + ".") in bare for m in _NON_TARGET_TLD_MARKERS):
        return True
    return False


@dataclass(frozen=True)
class NichePreset:
    id: str
    label: str
    avg_deal_usd: int
    osm_filters: tuple[tuple[str, str], ...]
    search_query: str
    nominatim_queries: tuple[str, ...] = ()
    group: str = "General"


NICHE_PRESETS: dict[str, NichePreset] = {
    # --- Hospitality, Hotels & Tourism ---
    "hotels_resorts": NichePreset(
        id="hotels_resorts",
        label="Hotels, Resorts & Boutique Stays",
        avg_deal_usd=2200,
        osm_filters=(("tourism", "hotel"), ("tourism", "resort")),
        search_query="boutique hotel resort",
        nominatim_queries=("[tourism=hotel]", "hotel", "resort"),
        group="Hospitality & Tourism",
    ),
    "travel_agencies": NichePreset(
        id="travel_agencies",
        label="Travel Agencies & Tour Operators",
        avg_deal_usd=1600,
        osm_filters=(("shop", "travel_agency"), ("office", "travel_agent")),
        search_query="travel agency tour operator",
        nominatim_queries=("[shop=travel_agency]", "travel agency", "tour"),
        group="Hospitality & Tourism",
    ),
    "vacation_rentals": NichePreset(
        id="vacation_rentals",
        label="Guest Houses, Villas & Hostels",
        avg_deal_usd=1300,
        osm_filters=(("tourism", "guest_house"), ("tourism", "hostel"), ("tourism", "apartment")),
        search_query="guest house hostel vacation rental",
        nominatim_queries=("[tourism=guest_house]", "[tourism=hostel]", "guesthouse"),
        group="Hospitality & Tourism",
    ),
    "coffee_restaurants": NichePreset(
        id="coffee_restaurants",
        label="Specialty Coffee & Boutique Restaurants",
        avg_deal_usd=950,
        osm_filters=(("amenity", "cafe"), ("amenity", "restaurant")),
        search_query="specialty coffee restaurant",
        nominatim_queries=("[amenity=cafe]", "[amenity=restaurant]", "coffee"),
        group="Hospitality & Tourism",
    ),
    "wedding_events": NichePreset(
        id="wedding_events",
        label="Wedding Venues & Event Planners",
        avg_deal_usd=1800,
        osm_filters=(("amenity", "events_venue"),),
        search_query="wedding venue event planner",
        nominatim_queries=("[amenity=events_venue]", "wedding", "event venue"),
        group="Hospitality & Tourism",
    ),
    # --- Automotive & Mobility ---
    "car_dealerships": NichePreset(
        id="car_dealerships",
        label="Car Dealerships & Auto Showrooms",
        avg_deal_usd=2000,
        osm_filters=(("shop", "car"),),
        search_query="car dealership auto showroom",
        nominatim_queries=("[shop=car]", "car dealer", "motors"),
        group="Automotive & Mobility",
    ),
    "car_rental": NichePreset(
        id="car_rental",
        label="Car Rentals & Yacht / Boat Charters",
        avg_deal_usd=1500,
        osm_filters=(("amenity", "car_rental"), ("amenity", "boat_rental")),
        search_query="car rental yacht charter",
        nominatim_queries=("[amenity=car_rental]", "car rental", "yacht"),
        group="Automotive & Mobility",
    ),
    "auto_repair": NichePreset(
        id="auto_repair",
        label="Auto Repair, Body Shops & Detailing",
        avg_deal_usd=1100,
        osm_filters=(("shop", "car_repair"),),
        search_query="auto repair detailing shop",
        nominatim_queries=("[shop=car_repair]", "auto repair"),
        group="Automotive & Mobility",
    ),
    # --- Healthcare & Medical Clinics ---
    "dental": NichePreset(
        id="dental",
        label="Dental Clinics & Orthodontics",
        avg_deal_usd=1500,
        osm_filters=(("amenity", "dentist"), ("healthcare", "dentist")),
        search_query="dental clinic",
        nominatim_queries=("[amenity=dentist]", "dental"),
        group="Healthcare & Clinics",
    ),
    "medspa": NichePreset(
        id="medspa",
        label="MedSpas, Hair Transplant & Aesthetic Clinics",
        avg_deal_usd=1800,
        osm_filters=(("shop", "beauty"), ("leisure", "spa"), ("amenity", "clinic")),
        search_query="medspa aesthetic clinic",
        nominatim_queries=("[shop=beauty]", "spa", "[amenity=clinic]"),
        group="Healthcare & Clinics",
    ),
    "medical_clinics": NichePreset(
        id="medical_clinics",
        label="Private Medical Clinics & Specialists",
        avg_deal_usd=1800,
        osm_filters=(("amenity", "clinic"), ("amenity", "doctors")),
        search_query="private medical clinic doctor",
        nominatim_queries=("[amenity=clinic]", "[amenity=doctors]", "medical center"),
        group="Healthcare & Clinics",
    ),
    "physio_chiro": NichePreset(
        id="physio_chiro",
        label="Physiotherapy, Chiropractors & Wellness",
        avg_deal_usd=1300,
        osm_filters=(("healthcare", "physiotherapist"), ("healthcare", "chiropractor")),
        search_query="physiotherapy chiropractor clinic",
        nominatim_queries=("physiotherapy", "chiropractor", "physical therapy"),
        group="Healthcare & Clinics",
    ),
    "opticians": NichePreset(
        id="opticians",
        label="Opticians & Eye Care Clinics",
        avg_deal_usd=1300,
        osm_filters=(("shop", "optician"),),
        search_query="optician eye care clinic",
        nominatim_queries=("[shop=optician]", "optical", "eye clinic"),
        group="Healthcare & Clinics",
    ),
    "pharmacies": NichePreset(
        id="pharmacies",
        label="Pharmacies & Health Boutiques",
        avg_deal_usd=1100,
        osm_filters=(("amenity", "pharmacy"),),
        search_query="pharmacy health store",
        nominatim_queries=("[amenity=pharmacy]", "pharmacy"),
        group="Healthcare & Clinics",
    ),
    "vet_clinic": NichePreset(
        id="vet_clinic",
        label="Veterinary Clinics & Pet Hospitals",
        avg_deal_usd=1300,
        osm_filters=(("amenity", "veterinary"),),
        search_query="veterinary clinic",
        nominatim_queries=("[amenity=veterinary]", "animal hospital"),
        group="Healthcare & Clinics",
    ),
    # --- Professional & B2B Services ---
    "law_firm": NichePreset(
        id="law_firm",
        label="Law Firms & Attorneys",
        avg_deal_usd=2000,
        osm_filters=(("office", "lawyer"),),
        search_query="law firm attorney",
        nominatim_queries=("[office=lawyer]", "law firm", "attorney"),
        group="Professional & B2B Services",
    ),
    "accounting_tax": NichePreset(
        id="accounting_tax",
        label="Accounting, Tax & CPA Firms",
        avg_deal_usd=1600,
        osm_filters=(("office", "accountant"), ("office", "tax_advisor")),
        search_query="accounting cpa tax firm",
        nominatim_queries=("[office=accountant]", "accountant", "cpa"),
        group="Professional & B2B Services",
    ),
    "insurance": NichePreset(
        id="insurance",
        label="Insurance Agencies & Brokers",
        avg_deal_usd=1500,
        osm_filters=(("office", "insurance"),),
        search_query="insurance agency broker",
        nominatim_queries=("[office=insurance]", "insurance"),
        group="Professional & B2B Services",
    ),
    "architecture_design": NichePreset(
        id="architecture_design",
        label="Architecture & Interior Design Studios",
        avg_deal_usd=2200,
        osm_filters=(("office", "architect"), ("shop", "interior_decoration")),
        search_query="architecture interior design studio",
        nominatim_queries=("[office=architect]", "architect", "interior design"),
        group="Professional & B2B Services",
    ),
    "it_consulting": NichePreset(
        id="it_consulting",
        label="IT, Marketing & B2B Consulting Firms",
        avg_deal_usd=1800,
        osm_filters=(("office", "it"), ("office", "consulting"), ("office", "advertising_agency")),
        search_query="it consulting marketing agency",
        nominatim_queries=("[office=it]", "[office=consulting]", "consulting"),
        group="Professional & B2B Services",
    ),
    "logistics_moving": NichePreset(
        id="logistics_moving",
        label="Logistics, Moving & Storage Companies",
        avg_deal_usd=1500,
        osm_filters=(("office", "logistics"), ("office", "moving_company")),
        search_query="moving company logistics storage",
        nominatim_queries=("moving", "logistics", "storage"),
        group="Professional & B2B Services",
    ),
    # --- Real Estate & Home Services ---
    "real_estate": NichePreset(
        id="real_estate",
        label="Real Estate Agencies & Property Developers",
        avg_deal_usd=1600,
        osm_filters=(("office", "estate_agent"),),
        search_query="real estate agency",
        nominatim_queries=("[office=estate_agent]", "real estate"),
        group="Real Estate & Construction",
    ),
    "roofing_hvac": NichePreset(
        id="roofing_hvac",
        label="Roofing, HVAC & Plumbing Contractors",
        avg_deal_usd=1400,
        osm_filters=(
            ("craft", "roofer"),
            ("craft", "hvac"),
            ("craft", "plumber"),
            ("office", "construction_company"),
        ),
        search_query="roofing hvac plumbing contractor",
        nominatim_queries=("roofing", "plumbing", "[craft=hvac]", "[craft=plumber]"),
        group="Real Estate & Construction",
    ),
    "solar_electrical": NichePreset(
        id="solar_electrical",
        label="Solar Energy & Electrical Contractors",
        avg_deal_usd=1800,
        osm_filters=(("craft", "electrician"), ("office", "energy_supplier")),
        search_query="solar electrical contractor",
        nominatim_queries=("[craft=electrician]", "solar", "electrical"),
        group="Real Estate & Construction",
    ),
    "landscaping_remodel": NichePreset(
        id="landscaping_remodel",
        label="Landscaping, Pools & Home Remodeling",
        avg_deal_usd=1500,
        osm_filters=(("craft", "gardener"), ("shop", "kitchen"), ("shop", "swimming_pool")),
        search_query="landscaping pool remodeling contractor",
        nominatim_queries=("landscaping", "remodeling", "kitchen"),
        group="Real Estate & Construction",
    ),
    # --- Retail, Beauty, Fitness & Education ---
    "jewelry_luxury": NichePreset(
        id="jewelry_luxury",
        label="Jewelry, Watches & Luxury Boutiques",
        avg_deal_usd=1800,
        osm_filters=(("shop", "jewelry"), ("shop", "watches")),
        search_query="jewelry watch boutique",
        nominatim_queries=("[shop=jewelry]", "jeweler", "jewelry"),
        group="Retail, Beauty, Fitness & Education",
    ),
    "furniture_decor": NichePreset(
        id="furniture_decor",
        label="Furniture & Home Decor Showrooms",
        avg_deal_usd=1600,
        osm_filters=(("shop", "furniture"),),
        search_query="furniture home decor showroom",
        nominatim_queries=("[shop=furniture]", "furniture"),
        group="Retail, Beauty, Fitness & Education",
    ),
    "salons_barbers": NichePreset(
        id="salons_barbers",
        label="Hair Salons, Barbers & Beauty Studios",
        avg_deal_usd=950,
        osm_filters=(("shop", "hairdresser"),),
        search_query="hair salon barber studio",
        nominatim_queries=("[shop=hairdresser]", "salon", "barber"),
        group="Retail, Beauty, Fitness & Education",
    ),
    "fitness": NichePreset(
        id="fitness",
        label="Gyms, Yoga & Boutique Fitness Studios",
        avg_deal_usd=1200,
        osm_filters=(("leisure", "fitness_centre"),),
        search_query="boutique fitness gym yoga",
        nominatim_queries=("[leisure=fitness_centre]", "fitness", "gym"),
        group="Retail, Beauty, Fitness & Education",
    ),
    "education_academies": NichePreset(
        id="education_academies",
        label="Private Academies, Language & Driving Schools",
        avg_deal_usd=1400,
        osm_filters=(("amenity", "language_school"), ("amenity", "driving_school"), ("amenity", "music_school")),
        search_query="language school driving academy",
        nominatim_queries=("[amenity=language_school]", "[amenity=driving_school]", "academy"),
        group="Retail, Beauty, Fitness & Education",
    ),
}

# Pre-seeded major market coordinates + runtime cache to skip extra geocode hops
_GEOCODE_CACHE: dict[str, tuple[float, float]] = {
    "austin, tx": (30.2672, -97.7431),
    "miami, fl": (25.7617, -80.1918),
    "denver, co": (39.7392, -104.9903),
    "seattle, wa": (47.6062, -122.3321),
    "chicago, il": (41.8781, -87.6298),
    "los angeles, ca": (34.0522, -118.2437),
    "los angeles": (34.0522, -118.2437),
    "new york, ny": (40.7128, -74.0060),
    "london, uk": (51.5074, -0.1278),
    "london": (51.5074, -0.1278),
    "toronto, canada": (43.6532, -79.3832),
    "toronto, ca": (43.6532, -79.3832),
    "sydney, australia": (-33.8688, 151.2093),
    "sydney, au": (-33.8688, 151.2093),
    "antalya, turkey": (36.8969, 30.7133),
    "antalya": (36.8969, 30.7133),
    "istanbul, turkey": (41.0082, 28.9784),
    "istanbul": (41.0082, 28.9784),
    "dubai, uae": (25.2048, 55.2708),
    "dubai": (25.2048, 55.2708),
    "berlin, germany": (52.5200, 13.4050),
}

CITY_PRESETS: tuple[str, ...] = (
    "Austin, TX",
    "Miami, FL",
    "Denver, CO",
    "Seattle, WA",
    "Chicago, IL",
    "London, UK",
    "Toronto, Canada",
    "Sydney, Australia",
)


@dataclass
class DiscoveredProspect:
    company_name: str
    domain: str
    website_url: str
    niche: str
    location: str
    contact_email: str = ""
    phone: str = ""
    address: str = ""
    rating: float | None = None
    review_count: int | None = None
    tech_stack: list[str] = field(default_factory=list)
    socials: dict[str, str] = field(default_factory=dict)
    has_https: bool = True
    redesign_signals: list[str] = field(default_factory=list)
    source: str = "osm"
    estimated_deal_usd: int = 1200


DEMO_PROSPECTS_BY_NICHE: dict[str, list[dict[str, Any]]] = {
    "dental": [
        {
            "company_name": "BrightSmile Family Dental",
            "website_url": "http://brightsmile-dental-demo.com",
            "contact_email": "appointments@brightsmile-dental-demo.com",
            "phone": "+1 (512) 555-0148",
            "address": "410 Congress Ave",
            "rating": 4.3,
            "review_count": 87,
            "tech_stack": ["WordPress", "Legacy jQuery"],
            "redesign_signals": ["No HTTPS", "Legacy WordPress", "Outdated Mobile Layout"],
        },
        {
            "company_name": "Oakridge Cosmetic Dentistry",
            "website_url": "https://oakridge-cosmetic-demo.com",
            "contact_email": "frontdesk@oakridge-cosmetic-demo.com",
            "phone": "+1 (512) 555-0192",
            "address": "1820 S Lamar Blvd",
            "rating": 4.6,
            "review_count": 134,
            "tech_stack": ["Wix"],
            "redesign_signals": ["Slow Wix Bundle", "Weak Above-the-Fold CTA"],
        },
        {
            "company_name": "Harbor View Dental Implants",
            "website_url": "http://harborview-implants-demo.com",
            "contact_email": "care@harborview-implants-demo.com",
            "phone": "+1 (512) 555-0174",
            "address": "920 West 6th St",
            "rating": 4.1,
            "review_count": 52,
            "tech_stack": ["GoDaddy Builder"],
            "redesign_signals": ["No HTTPS", "Template Builder"],
        },
        {
            "company_name": "Cedar Park Orthodontics",
            "website_url": "https://cedarpark-ortho-demo.com",
            "contact_email": "hello@cedarpark-ortho-demo.com",
            "phone": "+1 (512) 555-0115",
            "address": "2500 Bee Cave Rd",
            "rating": 4.8,
            "review_count": 211,
            "tech_stack": ["WordPress"],
            "redesign_signals": ["Missing Schema Markup"],
        },
    ],
    "law_firm": [
        {
            "company_name": "Whitmore & Vance Injury Law",
            "website_url": "http://whitmorevance-law-demo.com",
            "contact_email": "intake@whitmorevance-law-demo.com",
            "phone": "+1 (305) 555-0188",
            "address": "801 Brickell Ave",
            "rating": 4.4,
            "review_count": 64,
            "tech_stack": ["WordPress", "Legacy jQuery"],
            "redesign_signals": ["No HTTPS", "Legacy WordPress"],
        },
        {
            "company_name": "Sterling Corporate Counsel",
            "website_url": "https://sterling-counsel-demo.com",
            "contact_email": "partners@sterling-counsel-demo.com",
            "phone": "+1 (305) 555-0123",
            "address": "200 S Biscayne Blvd",
            "rating": 4.7,
            "review_count": 41,
            "tech_stack": ["Squarespace"],
            "redesign_signals": ["Missing Lead Capture Form"],
        },
        {
            "company_name": "Bayside Family Law Group",
            "website_url": "http://bayside-familylaw-demo.com",
            "contact_email": "office@bayside-familylaw-demo.com",
            "phone": "+1 (305) 555-0166",
            "address": "1450 Coral Way",
            "rating": 4.2,
            "review_count": 93,
            "tech_stack": ["Joomla"],
            "redesign_signals": ["No HTTPS", "Legacy CMS (Joomla)"],
        },
    ],
    "roofing_hvac": [
        {
            "company_name": "Summit Peak Roofing & Exteriors",
            "website_url": "http://summitpeak-roofing-demo.com",
            "contact_email": "estimates@summitpeak-roofing-demo.com",
            "phone": "+1 (303) 555-0190",
            "address": "1640 Blake St",
            "rating": 4.5,
            "review_count": 119,
            "tech_stack": ["WordPress", "Legacy jQuery"],
            "redesign_signals": ["No HTTPS", "Unoptimized Hero Images"],
        },
        {
            "company_name": "MileHigh Comfort HVAC",
            "website_url": "https://milehigh-hvac-demo.com",
            "contact_email": "dispatch@milehigh-hvac-demo.com",
            "phone": "+1 (303) 555-0131",
            "address": "3210 Brighton Blvd",
            "rating": 4.3,
            "review_count": 78,
            "tech_stack": ["Wix"],
            "redesign_signals": ["Slow Mobile Speed", "Wix Builder"],
        },
        {
            "company_name": "Ironclad Plumbing & Heating",
            "website_url": "http://ironclad-plumbing-demo.com",
            "contact_email": "service@ironclad-plumbing-demo.com",
            "phone": "+1 (303) 555-0177",
            "address": "980 Broadway",
            "rating": 4.0,
            "review_count": 46,
            "tech_stack": ["GoDaddy Builder"],
            "redesign_signals": ["No HTTPS", "Missing Click-to-Call CTA"],
        },
    ],
    "coffee_restaurants": [
        {
            "company_name": "Nordic Roast Coffee Co.",
            "website_url": "https://nordic-roast-coffee-demo.com",
            "contact_email": "wholesale@nordic-roast-coffee-demo.com",
            "phone": "+1 (206) 555-0142",
            "address": "1512 Pike St",
            "rating": 4.7,
            "review_count": 312,
            "tech_stack": ["Shopify"],
            "redesign_signals": ["Missing Meta Description", "Heavy Image Assets"],
        },
        {
            "company_name": "Velvet Crema Roastery",
            "website_url": "http://velvetcrema-roastery-demo.com",
            "contact_email": "hello@velvetcrema-roastery-demo.com",
            "phone": "+1 (206) 555-0185",
            "address": "418 Ballard Ave NW",
            "rating": 4.5,
            "review_count": 168,
            "tech_stack": ["Squarespace"],
            "redesign_signals": ["No HTTPS", "No Online Subscription CTA"],
        },
        {
            "company_name": "Hearthstone Artisan Bistro",
            "website_url": "https://hearthstone-bistro-demo.com",
            "contact_email": "bookings@hearthstone-bistro-demo.com",
            "phone": "+1 (206) 555-0160",
            "address": "2210 1st Ave",
            "rating": 4.4,
            "review_count": 205,
            "tech_stack": ["WordPress"],
            "redesign_signals": ["PDF-Only Menu", "Slow TTFB"],
        },
    ],
}


def _clean_website_url(raw: str) -> tuple[str, str] | None:
    """Normalize a raw website URL and reject social/directory domains."""
    url = (raw or "").strip()
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().strip()
    if ":" in host:
        host = host.split(":", 1)[0]
    if not host or "." not in host:
        return None
    bare = host.removeprefix("www.")
    if is_non_target_domain(bare):
        return None
    clean_url = f"{parsed.scheme}://{host}{parsed.path if parsed.path not in ('', '/') else ''}"
    return clean_url, bare


def _resolve_niche_preset(niche_input: str) -> NichePreset:
    key = (niche_input or "dental").strip().lower()
    if key in NICHE_PRESETS:
        return NICHE_PRESETS[key]
    for preset in NICHE_PRESETS.values():
        if key in preset.label.lower() or key in preset.search_query.lower():
            return preset
    # Dynamic custom niche search — searches Nominatim directly with user's exact keyword!
    clean_custom = (niche_input or "Local Business").strip()
    return NichePreset(
        id="custom",
        label=clean_custom.title() if clean_custom.islower() else clean_custom,
        avg_deal_usd=1400,
        osm_filters=(("office", "company"), ("shop", "yes"), ("tourism", "hotel")),
        search_query=clean_custom,
        nominatim_queries=(clean_custom,),
        group="Custom Industry",
    )


def _extract_valid_emails(text: str, domain: str = "") -> list[str]:
    """Extract clean business emails from HTML text / mailto links (decodes %20 and rejects junk/gov)."""
    # Decode URL-encoded mailto prefixes like '%20info@company.com' before regex matching
    decoded = re.sub(r"%20", " ", unquote(text or ""), flags=re.I)
    found = EMAIL_RE.findall(decoded)
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in found:
        email = raw.strip().strip(".,;:!?()[]{}<>\"'").lower()
        if not email or "%" in email or email in seen or len(email) > 120:
            continue
        if any(email.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")):
            continue
        local, _, host = email.partition("@")
        if not local or not host or "." not in host:
            continue
        if not local[0].isalnum():
            continue
        if host in JUNK_EMAIL_DOMAINS or any(host.endswith("." + j) for j in JUNK_EMAIL_DOMAINS):
            continue
        if is_non_target_domain(host):
            continue
        if local.startswith(("noreply", "no-reply", "donotreply")):
            continue
        seen.add(email)
        cleaned.append(email)

    # Prefer emails on the business's own domain first
    if domain:
        bare = domain.lower().removeprefix("www.")
        cleaned.sort(key=lambda e: (0 if e.endswith("@" + bare) else 1, e))
    return cleaned


def _detect_tech_and_signals(html_text: str, url: str) -> tuple[list[str], list[str]]:
    """Detect website CMS/builder stack and redesign sales signals from HTML."""
    lower = html_text.lower()
    tech: list[str] = []
    signals: list[str] = []

    checks = [
        ("WordPress", ("wp-content/", "wp-includes/", 'name="generator" content="wordpress')),
        ("Wix", ("wixstatic.com", "wix.com", "x-wix-")),
        ("Squarespace", ("static1.squarespace.com", "squarespace.com")),
        ("Shopify", ("cdn.shopify.com", "shopify.theme")),
        ("Webflow", ("assets.website-files.com", "webflow.js")),
        ("GoDaddy Builder", ("wsimg.com", "godaddy.com/websites")),
        ("Joomla", ('content="joomla', "/media/jui/")),
        ("Drupal", ("drupal.js", "sites/default/files")),
    ]
    for label, markers in checks:
        if any(m in lower for m in markers):
            tech.append(label)

    if re.search(r"jquery[-.]1\.\d|jquery[-.]2\.\d", lower):
        tech.append("Legacy jQuery")
        signals.append("Legacy jQuery")

    if url.startswith("http://"):
        signals.append("No HTTPS")
    if "viewport" not in lower:
        signals.append("Missing Mobile Viewport")
    if "WordPress" in tech:
        signals.append("WordPress Redesign Target")
    elif "Wix" in tech or "GoDaddy Builder" in tech:
        signals.append("DIY Website Builder")
    if "application/ld+json" not in lower:
        signals.append("No Structured SEO Schema")

    return tech[:4], signals[:4]


def _extract_socials(soup: BeautifulSoup) -> dict[str, str]:
    socials: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        low = href.lower()
        if "linkedin.com/" in low and "linkedin" not in socials:
            socials["linkedin"] = href
        elif "instagram.com/" in low and "instagram" not in socials:
            socials["instagram"] = href
        elif "facebook.com/" in low and "facebook" not in socials:
            socials["facebook"] = href
        elif ("twitter.com/" in low or "x.com/" in low) and "x" not in socials:
            socials["x"] = href
    return socials


async def enrich_prospect_website(
    url: str,
    *,
    timeout: float = 7.0,
) -> dict[str, Any]:
    """Fetch a prospect website (+ /contact page if linked) to extract email, phone, tech stack, and socials."""
    cleaned = _clean_website_url(url)
    if cleaned is None:
        return {
            "url": url,
            "contact_email": "",
            "phone": "",
            "tech_stack": [],
            "socials": {},
            "has_https": url.startswith("https://"),
            "redesign_signals": [],
            "enriched": False,
        }

    norm_url, domain = cleaned
    emails: list[str] = []
    phone = ""
    tech_stack: list[str] = []
    socials: dict[str, str] = {}
    signals: list[str] = []
    final_url = norm_url

    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        try:
            resp = await client.get(norm_url)
            final_url = str(resp.url)
            html_text = resp.text[:250_000]
        except Exception:
            return {
                "url": norm_url,
                "domain": domain,
                "contact_email": "",
                "phone": "",
                "tech_stack": [],
                "socials": {},
                "has_https": norm_url.startswith("https://"),
                "redesign_signals": ["Site Unreachable / Slow"],
                "enriched": False,
            }

        # Skip parked/for-sale redirects (e.g., Sedo, Dan, Afternic, GoDaddy parking)
        final_host = (urlparse(final_url).hostname or "").lower().removeprefix("www.")
        low_url = final_url.lower()
        if (
            is_non_target_domain(final_host)
            or "utm_medium=parking" in low_url
            or "sales_lander" in low_url
            or "domain for sale" in html_text[:4000].lower()
            or "buy this domain" in html_text[:4000].lower()
        ):
            return {
                "url": final_url,
                "domain": domain,
                "contact_email": "",
                "phone": "",
                "tech_stack": [],
                "socials": {},
                "has_https": final_url.startswith("https://"),
                "redesign_signals": ["Parked / Non-Target Domain"],
                "enriched": False,
            }

        soup = BeautifulSoup(html_text, "html.parser")
        tech_stack, signals = _detect_tech_and_signals(html_text, final_url)
        socials = _extract_socials(soup)

        # Mailto & tel links first (URL-decode to strip leading %20 spaces)
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.lower().startswith("mailto:"):
                raw_mailto = unquote(href[7:].split("?")[0]).strip()
                emails.extend(_extract_valid_emails(raw_mailto, domain))
            elif href.lower().startswith("tel:") and not phone:
                phone = href[4:].strip()

        emails.extend(_extract_valid_emails(html_text, domain))

        # If no email found on homepage, check Contact / Impressum pages (multilingual worldwide support)
        if not emails:
            contact_keywords = (
                "contact",
                "get-in-touch",
                "contatt",     # Italian: contatti, contattaci
                "contacto",    # Spanish
                "contato",     # Portuguese
                "kontakt",     # German / Polish / Scandinavian
                "impressum",   # German / Austrian / Swiss legal notice (always has email!)
                "iletisim",    # Turkish
                "iletişim",    # Turkish UTF-8
                "contacter",   # French
                "mentions-legales",  # French legal notice
                "about",
                "chi-siamo",
            )
            contact_candidates: list[str] = []
            for a in soup.find_all("a", href=True):
                label = (a.get_text(" ", strip=True) or "").lower()
                href = a["href"].strip()
                if any(k in label or k in href.lower() for k in contact_keywords):
                    candidate = urljoin(final_url, href)
                    if (
                        urlparse(candidate).netloc.lower().removeprefix("www.") == domain
                        and candidate not in contact_candidates
                        and candidate != final_url
                    ):
                        contact_candidates.append(candidate)
                        if len(contact_candidates) >= 2:
                            break
            for contact_href in contact_candidates:
                try:
                    c_resp = await client.get(contact_href)
                    c_html = c_resp.text[:150_000]
                    emails.extend(_extract_valid_emails(c_html, domain))
                    if not phone:
                        m = PHONE_RE.search(BeautifulSoup(c_html, "html.parser").get_text(" "))
                        if m:
                            phone = m.group(0).strip()
                    if emails:
                        break
                except Exception:
                    pass

    # Deduplicate preserving priority order
    unique_emails = list(dict.fromkeys(emails))
    return {
        "url": final_url,
        "domain": domain,
        "contact_email": unique_emails[0] if unique_emails else "",
        "all_emails": unique_emails[:5],
        "phone": phone,
        "tech_stack": tech_stack,
        "socials": socials,
        "has_https": final_url.startswith("https://"),
        "redesign_signals": signals,
        "enriched": True,
    }


async def _geocode_location(client: httpx.AsyncClient, location: str) -> tuple[float, float] | None:
    """Resolve a city/region string to (lat, lon) with in-memory caching and fallback."""
    key = " ".join(location.lower().split())
    if key in _GEOCODE_CACHE:
        return _GEOCODE_CACHE[key]

    # 1) Try OpenStreetMap Nominatim (handles 'Austin, TX', 'London, UK', etc. accurately)
    try:
        geo_resp = await client.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": location, "format": "json", "limit": 1},
            timeout=10.0,
        )
        geo_resp.raise_for_status()
        places = geo_resp.json()
        if places:
            coords = (float(places[0]["lat"]), float(places[0]["lon"]))
            _GEOCODE_CACHE[key] = coords
            # Respect Nominatim 1 req/sec policy before subsequent POI search
            await asyncio.sleep(1.05)
            return coords
    except Exception:
        pass

    # 2) Fast free fallback: Open-Meteo Geocoding API
    try:
        city_only = location.split(",")[0].strip()
        om_resp = await client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city_only, "count": 5, "language": "en", "format": "json"},
            timeout=8.0,
        )
        om_resp.raise_for_status()
        results = om_resp.json().get("results") or []
        if results:
            # Prefer a result whose country/admin matches the trailing qualifier if given
            chosen = results[0]
            parts = [p.strip().lower() for p in location.split(",") if p.strip()]
            if len(parts) > 1:
                qualifier = parts[1]
                for cand in results:
                    haystack = " ".join(
                        str(cand.get(k, "")).lower()
                        for k in ("country", "country_code", "admin1", "admin2")
                    )
                    if qualifier in haystack or (qualifier == "uk" and "gb" in haystack):
                        chosen = cand
                        break
            coords = (float(chosen["latitude"]), float(chosen["longitude"]))
            _GEOCODE_CACHE[key] = coords
            return coords
    except Exception:
        pass

    return None


def _format_nominatim_address(item: dict[str, Any], fallback: str) -> str:
    addr = item.get("address") or {}
    parts = [
        " ".join(p for p in (addr.get("house_number", ""), addr.get("road", "")) if p).strip(),
        addr.get("suburb") or addr.get("neighbourhood") or "",
        addr.get("city") or addr.get("town") or addr.get("village") or "",
        addr.get("state") or "",
    ]
    clean = ", ".join(p for p in parts if p)
    return clean or fallback


async def _discover_via_osm(
    preset: NichePreset,
    location: str,
    limit: int,
) -> list[DiscoveredProspect]:
    """Query free OpenStreetMap Nominatim (bounded viewbox + extratags) with Overpass fallback."""
    prospects: list[DiscoveredProspect] = []
    seen_domains: set[str] = set()

    async with httpx.AsyncClient(
        timeout=16.0,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    ) as client:
        coords = await _geocode_location(client, location)
        if not coords:
            return []

        lat, lon = coords
        # ~22km radius around city center; Nominatim viewbox order is west,north,east,south
        delta = 0.20
        viewbox = f"{lon - delta:.5f},{lat + delta:.5f},{lon + delta:.5f},{lat - delta:.5f}"

        queries = preset.nominatim_queries or tuple(f"[{k}={v}]" for k, v in preset.osm_filters)
        last_err: Exception | None = None

        # Primary fast live engine: Nominatim bounded POI search with extratags=1
        for idx, query_str in enumerate(queries):
            if len(prospects) >= limit:
                break
            if idx > 0:
                await asyncio.sleep(1.05)
            try:
                resp = await client.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={
                        "q": query_str,
                        "viewbox": viewbox,
                        "bounded": 1,
                        "format": "jsonv2",
                        "extratags": 1,
                        "addressdetails": 1,
                        "limit": 40,
                    },
                    timeout=14.0,
                )
                resp.raise_for_status()
                items = resp.json()
                if not isinstance(items, list):
                    continue
                for item in items:
                    extratags = item.get("extratags") or {}
                    raw_web = (
                        extratags.get("website")
                        or extratags.get("contact:website")
                        or extratags.get("url")
                        or ""
                    )
                    cleaned = _clean_website_url(raw_web)
                    if not cleaned:
                        continue
                    url, domain = cleaned
                    if domain in seen_domains:
                        continue
                    seen_domains.add(domain)

                    name = (
                        item.get("name")
                        or domain.split(".")[0].replace("-", " ").title()
                    ).strip()
                    email = (
                        extratags.get("email") or extratags.get("contact:email") or ""
                    ).strip()
                    phone = (
                        extratags.get("phone") or extratags.get("contact:phone") or ""
                    ).strip()
                    address = _format_nominatim_address(item, location)

                    prospects.append(
                        DiscoveredProspect(
                            company_name=name,
                            domain=domain,
                            website_url=url,
                            niche=preset.label,
                            location=location,
                            contact_email=email,
                            phone=phone,
                            address=address,
                            has_https=url.startswith("https://"),
                            source="osm",
                            estimated_deal_usd=preset.avg_deal_usd,
                        )
                    )
                    if len(prospects) >= limit:
                        break
            except Exception as exc:
                last_err = exc
                continue

        # Secondary live fallback: Overpass API only if Nominatim returned zero listings
        if not prospects:
            south, north = lat - 0.14, lat + 0.14
            west, east = lon - 0.14, lon + 0.14
            bbox = f"{south:.5f},{west:.5f},{north:.5f},{east:.5f}"

            clauses = []
            for k, v in preset.osm_filters:
                clauses.append(f'nwr["{k}"="{v}"]["website"]({bbox});')
                clauses.append(f'nwr["{k}"="{v}"]["contact:website"]({bbox});')

            overpass_query = (
                f"[out:json][timeout:10];\n(\n  "
                + "\n  ".join(clauses)
                + f"\n);\nout tags {max(limit * 3, 30)};"
            )

            data: dict[str, Any] = {}
            for endpoint in (
                "https://overpass-api.de/api/interpreter",
                "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            ):
                try:
                    ov_resp = await client.post(
                        endpoint, data={"data": overpass_query}, timeout=12.0
                    )
                    ov_resp.raise_for_status()
                    if "json" not in ov_resp.headers.get("content-type", "").lower():
                        continue
                    parsed = ov_resp.json()
                    if isinstance(parsed, dict) and parsed.get("elements"):
                        data = parsed
                        break
                except Exception as exc:
                    last_err = exc
                    continue

            for el in data.get("elements", []):
                tags = el.get("tags") or {}
                raw_web = tags.get("website") or tags.get("contact:website") or ""
                cleaned = _clean_website_url(raw_web)
                if not cleaned:
                    continue
                url, domain = cleaned
                if domain in seen_domains:
                    continue
                seen_domains.add(domain)

                name = (
                    tags.get("name") or domain.split(".")[0].replace("-", " ").title()
                ).strip()
                email = (tags.get("email") or tags.get("contact:email") or "").strip()
                phone = (tags.get("phone") or tags.get("contact:phone") or "").strip()
                addr_parts = [
                    tags.get("addr:housenumber", ""),
                    tags.get("addr:street", ""),
                    tags.get("addr:city", ""),
                ]
                address = " ".join(p for p in addr_parts if p).strip() or location

                prospects.append(
                    DiscoveredProspect(
                        company_name=name,
                        domain=domain,
                        website_url=url,
                        niche=preset.label,
                        location=location,
                        contact_email=email,
                        phone=phone,
                        address=address,
                        has_https=url.startswith("https://"),
                        source="osm",
                        estimated_deal_usd=preset.avg_deal_usd,
                    )
                )
                if len(prospects) >= limit:
                    break

            if not prospects and last_err:
                raise last_err

    return prospects


async def _discover_via_serper(
    preset: NichePreset,
    location: str,
    limit: int,
) -> list[DiscoveredProspect]:
    """Query Serper.dev Google Places endpoint when SERPER_API_KEY is configured."""
    if not settings.SERPER_API_KEY:
        raise RuntimeError("SERPER_API_KEY is not configured in .env")

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://google.serper.dev/places",
            headers={
                "X-API-KEY": settings.SERPER_API_KEY,
                "Content-Type": "application/json",
            },
            json={"q": f"{preset.search_query} in {location}", "num": min(limit * 2, 20)},
        )
        resp.raise_for_status()
        payload = resp.json()

    prospects: list[DiscoveredProspect] = []
    seen: set[str] = set()
    for item in payload.get("places", []):
        cleaned = _clean_website_url(item.get("website", ""))
        if not cleaned:
            continue
        url, domain = cleaned
        if domain in seen:
            continue
        seen.add(domain)
        prospects.append(
            DiscoveredProspect(
                company_name=item.get("title") or domain,
                domain=domain,
                website_url=url,
                niche=preset.label,
                location=location,
                phone=item.get("phoneNumber", ""),
                address=item.get("address", location),
                rating=item.get("rating"),
                review_count=item.get("ratingCount"),
                has_https=url.startswith("https://"),
                source="serper",
                estimated_deal_usd=preset.avg_deal_usd,
            )
        )
        if len(prospects) >= limit:
            break
    return prospects


async def _discover_via_google_places(
    preset: NichePreset,
    location: str,
    limit: int,
) -> list[DiscoveredProspect]:
    """Query Google Places API v1 (Text Search) when GOOGLE_PLACES_API_KEY is configured."""
    if not settings.GOOGLE_PLACES_API_KEY:
        raise RuntimeError("GOOGLE_PLACES_API_KEY is not configured in .env")

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://places.googleapis.com/v1/places:searchText",
            headers={
                "X-Goog-Api-Key": settings.GOOGLE_PLACES_API_KEY,
                "X-Goog-FieldMask": (
                    "places.displayName,places.websiteUri,places.nationalPhoneNumber,"
                    "places.formattedAddress,places.rating,places.userRatingCount"
                ),
                "Content-Type": "application/json",
            },
            json={
                "textQuery": f"{preset.search_query} in {location}",
                "maxResultCount": min(limit * 2, 20),
            },
        )
        resp.raise_for_status()
        payload = resp.json()

    prospects: list[DiscoveredProspect] = []
    seen: set[str] = set()
    for item in payload.get("places", []):
        cleaned = _clean_website_url(item.get("websiteUri", ""))
        if not cleaned:
            continue
        url, domain = cleaned
        if domain in seen:
            continue
        seen.add(domain)
        display_name = (item.get("displayName") or {}).get("text") or domain
        prospects.append(
            DiscoveredProspect(
                company_name=display_name,
                domain=domain,
                website_url=url,
                niche=preset.label,
                location=location,
                phone=item.get("nationalPhoneNumber", ""),
                address=item.get("formattedAddress", location),
                rating=item.get("rating"),
                review_count=item.get("userRatingCount"),
                has_https=url.startswith("https://"),
                source="google_places",
                estimated_deal_usd=preset.avg_deal_usd,
            )
        )
        if len(prospects) >= limit:
            break
    return prospects


def _discover_demo_prospects(
    preset: NichePreset,
    location: str,
    limit: int,
) -> list[DiscoveredProspect]:
    """Deterministic curated B2B prospect list for instant previews and offline tests."""
    pool = DEMO_PROSPECTS_BY_NICHE.get(preset.id) or DEMO_PROSPECTS_BY_NICHE["dental"]
    results: list[DiscoveredProspect] = []
    for row in pool[:limit]:
        cleaned = _clean_website_url(row["website_url"])
        if not cleaned:
            continue
        url, domain = cleaned
        results.append(
            DiscoveredProspect(
                company_name=row["company_name"],
                domain=domain,
                website_url=url,
                niche=preset.label,
                location=location,
                contact_email=row.get("contact_email", ""),
                phone=row.get("phone", ""),
                address=f"{row.get('address', '')}, {location}".strip(", "),
                rating=row.get("rating"),
                review_count=row.get("review_count"),
                tech_stack=list(row.get("tech_stack", [])),
                has_https=url.startswith("https://"),
                redesign_signals=list(row.get("redesign_signals", [])),
                source="demo",
                estimated_deal_usd=preset.avg_deal_usd,
            )
        )
    return results


def get_provider_readiness() -> dict[str, dict[str, Any]]:
    """Report which discovery sources are ready without extra config vs API key configured."""
    return {
        "osm": {
            "label": "OpenStreetMap Places (Free Live)",
            "ready": True,
            "requires_key": False,
        },
        "serper": {
            "label": "Serper.dev Google Maps",
            "ready": bool(settings.SERPER_API_KEY),
            "requires_key": True,
            "env_var": "SERPER_API_KEY",
        },
        "google_places": {
            "label": "Google Places API v1",
            "ready": bool(settings.GOOGLE_PLACES_API_KEY),
            "requires_key": True,
            "env_var": "GOOGLE_PLACES_API_KEY",
        },
        "demo": {
            "label": "Instant Offline Demo Dataset",
            "ready": True,
            "requires_key": False,
        },
    }


async def discover_prospects(
    *,
    niche: str,
    location: str,
    limit: int = 10,
    provider: str = "auto",
    enrich_contacts: bool = True,
    demo_mode: bool = False,
) -> dict[str, Any]:
    """Discover target foreign businesses and optionally enrich with emails & tech stack."""
    preset = _resolve_niche_preset(niche)
    clean_location = (location or "Austin, TX").strip()
    clamped_limit = max(1, min(limit, 30))
    selected_provider = (provider or "auto").lower()
    note = ""

    if demo_mode or selected_provider == "demo":
        prospects = _discover_demo_prospects(preset, clean_location, clamped_limit)
        used_provider = "demo"
        note = "Loaded curated USD B2B prospect dataset (demo mode)."
    else:
        if selected_provider == "auto":
            if settings.SERPER_API_KEY:
                selected_provider = "serper"
            elif settings.GOOGLE_PLACES_API_KEY:
                selected_provider = "google_places"
            else:
                selected_provider = "osm"

        used_provider = selected_provider
        try:
            if selected_provider == "serper":
                prospects = await _discover_via_serper(preset, clean_location, clamped_limit)
            elif selected_provider == "google_places":
                prospects = await _discover_via_google_places(preset, clean_location, clamped_limit)
            else:
                prospects = await _discover_via_osm(preset, clean_location, clamped_limit)

            if not prospects and settings.ALLOW_DEMO_FALLBACK:
                prospects = _discover_demo_prospects(preset, clean_location, clamped_limit)
                used_provider = "demo_fallback"
                note = (
                    f"No live listings with websites matched '{preset.label}' in '{clean_location}' "
                    f"via {selected_provider}; showing curated sample prospects instead."
                )
        except Exception as exc:
            if settings.ALLOW_DEMO_FALLBACK:
                prospects = _discover_demo_prospects(preset, clean_location, clamped_limit)
                used_provider = "demo_fallback"
                note = f"Live lookup ({selected_provider}) failed ({exc.__class__.__name__}); loaded demo fallback."
            else:
                raise RuntimeError(f"Prospect discovery via {selected_provider} failed: {exc}") from exc

        # Concurrently enrich live prospects with public emails, phone, socials & tech stack
        if enrich_contacts and prospects and not used_provider.startswith("demo"):
            sem = asyncio.Semaphore(5)

            async def _enrich_one(p: DiscoveredProspect) -> None:
                async with sem:
                    info = await enrich_prospect_website(p.website_url, timeout=6.5)
                    if info.get("contact_email") and not p.contact_email:
                        p.contact_email = info["contact_email"]
                    if info.get("phone") and not p.phone:
                        p.phone = info["phone"]
                    if info.get("tech_stack"):
                        p.tech_stack = info["tech_stack"]
                    if info.get("socials"):
                        p.socials = info["socials"]
                    if info.get("redesign_signals"):
                        p.redesign_signals = info["redesign_signals"]
                    p.has_https = bool(info.get("has_https", p.has_https))

            await asyncio.gather(*[_enrich_one(p) for p in prospects])

    return {
        "niche": preset.label,
        "niche_id": preset.id,
        "location": clean_location,
        "provider_used": used_provider,
        "count": len(prospects),
        "note": note,
        "prospects": [asdict(p) for p in prospects],
    }
