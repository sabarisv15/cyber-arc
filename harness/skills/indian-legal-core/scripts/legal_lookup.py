#!/usr/bin/env python3
"""
Offline Indian Statutory Law CLI (stdlib sqlite3 only, zero network calls).
Adapted from GSMS-B/indian-legal-mcp (Apache-2.0 / MIT).
"""

import argparse
import json
import math
import os
import re
import sqlite3
import sys
from pathlib import Path

BASE_DIR = str(Path(__file__).resolve().parent.parent)
DB_FILE = os.environ.get("LEGAL_DB_PATH") or str(Path(BASE_DIR) / "data" / "legal.db")

ACT_DESCRIPTIONS = {
    # 10 Core Acts
    "BNS": "The primary criminal code of India, replacing the IPC. It defines criminal offenses and their punishments.",
    "BNSS": "The primary procedural law for the administration of criminal justice in India, replacing the CrPC. It outlines procedures for investigation, arrest, and trial.",
    "BSA": "The primary law governing the admissibility of evidence in Indian courts, replacing the Indian Evidence Act.",
    "IPC": "The former primary criminal code of India (repealed and replaced by BNS).",
    "CRPC": "The former procedural law for criminal justice (repealed and replaced by BNSS).",
    "IEA": "The former law governing evidence admissibility (repealed and replaced by BSA).",
    "COI": "The supreme law of India (2026 edition, incorporating amendments up to the 106th Amendment Act), establishing the framework of fundamental political code, rights, government structure, 12 schedules, and 3 appendices.",
    "CPC": "The primary procedural law for the administration of civil proceedings in India.",
    "MVA": "The primary law regulating all aspects of road transport vehicles, including traffic rules and vehicle registration.",
    "NIA": "The law regulating Promissory Notes, Bills of Exchange and Cheques (frequently used for dishonour of cheques under Section 138).",

    # 92 Added Official Acts (102 Acts Total)
    "AADHAAR": "Statutory framework for targeted delivery of subsidies, benefits and services through unique 12-digit Aadhaar identification numbers and UIDAI.",
    "ACA": "Comprehensive law governing domestic arbitration, international commercial arbitration, enforcement of foreign arbitral awards, and conciliation.",
    "ADVOCATES": "Law relating to legal practitioners, constitution of Bar Councils, admission, enrollment, and professional conduct of advocates.",
    "AIR": "Law for the prevention, control and abatement of air pollution and establishing pollution control boards.",
    "ARMS": "Law consolidating and amending the regulation of firearms, ammunition, licensing, and penalties for illicit arms.",
    "ATA": "Law providing for adjudication of disputes regarding recruitment and conditions of service of public servants.",
    "BRA": "Primary legislation regulating all banking companies in India, detailing RBI licensing, inspection, management, and governance powers.",
    "CA": "Comprehensive statute governing company incorporation, corporate governance, CSR, director duties, audits, mergers, and winding up under NCLT.",
    "CALPRA": "Law prohibiting the engagement of children in all occupations and regulating adolescent working conditions.",
    "CGST": "Comprehensive indirect tax statute levying tax on intra-State supply of goods and services.",
    "CHIT": "Statute regulating chit fund business, agreements, administration, and investor protections.",
    "COMMERCIAL_COURTS": "Statute establishing specialized Commercial Courts, Commercial Appellate Divisions, and fast-track adjudication of commercial disputes.",
    "COMPETITION": "Law prohibiting anti-competitive agreements, abuse of dominant position, regulating combinations, and establishing the CCI.",
    "CONTEMPT_COURTS": "Statute defining and limiting the powers of courts in punishing civil and criminal contempt.",
    "COPYRIGHT": "Comprehensive statute protecting rights of authors, artists, and creators in literary, dramatic, musical, artistic, and cinematographic works.",
    "COW": "Unified code consolidating laws on minimum wages, payment of wages, equal remuneration, and bonus.",
    "CPA": "Consumer rights statute establishing Consumer Disputes Redressal Commissions (District, State, National) and CCPA against unfair trade practices.",
    "CSS": "Unified code amalgamating social security laws concerning EPFO, ESIC, gratuity, maternity benefit, and unorganised workers.",
    "CUSTOMS": "Principal statute governing levy and collection of customs duties, import/export regulations, and anti-smuggling enforcement.",
    "DESIGNS": "Law governing the registration and protection of industrial designs and shape configurations.",
    "DPA": "Strict penal statute prohibiting the giving or taking of dowry in marriage ceremonies.",
    "DPDPA": "Comprehensive data protection statute governing processing of digital personal data, consent, individual rights, and Data Protection Board of India.",
    "DV": "Civil-criminal protective legislation providing emergency protection orders, residence orders, and monetary relief against domestic violence.",
    "EASEMENTS": "Statute defining the law relating to easements, licenses, servitudes, and natural water and light rights.",
    "EPA": "Umbrella legislation for the protection, conservation, and improvement of the environment and handling of hazardous substances.",
    "FCA": "Law establishing specialized Family Courts to promote conciliation and speedy settlement of marital and family disputes.",
    "FEMA": "Statute facilitating external trade, payments, and promoting orderly development and maintenance of foreign exchange markets.",
    "GI": "Statute providing for the registration and enhanced legal protection of geographical indications of goods.",
    "HAMA": "Personal law codifying rules regarding legal adoption of children and maintenance of wives, children, and elderly parents among Hindus.",
    "HMA": "Personal law governing marriage, solemnization, restitution of conjugal rights, judicial separation, and divorce among Hindus.",
    "HSA": "Law codifying intestate succession and property inheritance rights of coparceners, male and female heirs among Hindus.",
    "IBC": "Landmark code consolidating corporate insolvency resolution (CIRP), liquidation, and personal bankruptcy under NCLT/IBBI.",
    "ICA": "Fundamental statute defining principles of contract formation, performance, breach, damages, indemnity, guarantee, bailment, and agency.",
    "IGST": "Tax statute governing levy and collection of tax on inter-State supply of goods and services and imports.",
    "IPA": "Statute defining the nature of partnerships, rights and duties of partners, relations to third parties, and dissolution of firms.",
    "IRC": "Unified labor code consolidating laws on trade unions, conditions of employment, industrial disputes, strikes, and lockouts.",
    "ISA": "General law consolidating intestate and testamentary succession, wills, probates, and letters of administration across communities.",
    "IT_ACT": "Primary cyber law legislation regulating electronic commerce, digital signatures, cyber offenses, electronic evidence, and cyber security.",
    "JJ": "Statute catering to the care, protection, and rehabilitation of children in conflict with law and children in need of care.",
    "LA": "Statute prescribing periods of limitation for suits, appeals, and applications in courts, and barring stale claims.",
    "LSAA": "Law constituting legal services authorities to provide free and competent legal services to weaker sections and organising Lok Adalats.",
    "MWPSC": "Statute providing speedy and inexpensive maintenance tribunals and protection for senior citizens and parents.",
    "NDPS": "Stringent criminal statute prohibiting the manufacture, possession, sale, and trafficking of narcotic drugs and psychotropic substances.",
    "NGT": "Statute establishing the National Green Tribunal for effective and expeditious disposal of cases relating to environmental protection.",
    "OSH": "Unified labor code regulating safety, health, and welfare conditions in factories, mines, docks, and establishments.",
    "PATENTS": "Comprehensive law governing patent grants, patentability criteria, rights of patentee, compulsory licensing, and patent infringement.",
    "PCA": "Anti-corruption criminal legislation penalizing bribery, criminal misconduct, and undue advantages involving public servants.",
    "PCMA": "Legislation prohibiting child marriages, declaring them voidable/void, and punishing promoters and participants.",
    "PCRA": "Penal statute punishing the preaching and practice of 'Untouchability' and enforcement of any disability arising therefrom.",
    "PHRA": "Statute providing for the constitution of the National Human Rights Commission (NHRC), State Commissions, and Human Rights Courts.",
    "PMLA": "Comprehensive anti-money laundering legislation for confiscation of proceeds of crime and prosecution of money laundering offenses.",
    "POCSO": "Specialized child protection criminal statute penalizing sexual assault, sexual harassment, and child pornography with child-friendly judicial procedures.",
    "POSH": "Protective law mandating Internal Complaints Committees (ICC), inquiry mechanisms, and safe workplaces for women.",
    "RBI": "Foundational statutory charter establishing and empowering the Reserve Bank of India to regulate currency, monetary policy, and credit.",
    "RDBA": "Statute establishing Debt Recovery Tribunals (DRT) and DRAT for expeditious recovery of debts due to banks and financial institutions.",
    "REGISTRATION": "Statute governing compulsory and optional registration of documents affecting immovable property and rights.",
    "RERA": "Statute regulating real estate projects, mandating project registration, escrow accounts, consumer protections, and establishing RERA authorities/tribunals.",
    "RFCTLARR": "Statute ensuring fair compensation, mandatory rehabilitation, and transparent land acquisition for public/infrastructure purposes.",
    "RTI": "Landmark transparency statute securing citizen access to information held by public authorities, appointing PIOs and Information Commissions.",
    "SARFAESI": "Statute enabling banks and financial institutions to enforce security interests without court intervention and regulate asset reconstruction.",
    "SCST": "Special penal statute preventing atrocities against SC and ST members, establishing Special Courts and victim rehabilitation.",
    "SGA": "Statute defining the law relating to the contract of sale of goods, conditions, warranties, transfer of property, and unpaid seller remedies.",
    "SMA": "Civil marriage legislation providing a special form of marriage and civil divorce for parties irrespective of religion or faith.",
    "SRA": "Statute governing specific performance of contracts, injunctions, declarations, and recovery of possession of property.",
    "STAMP": "Fiscal statute governing the payment and verification of stamp duties on instruments, deeds, and commercial agreements.",
    "TPA": "Fundamental property legislation regulating sales, mortgages, leases, exchanges, and gifts of immovable property.",
    "TRADEMARKS": "Comprehensive statute governing the registration, protection, and prevention of fraudulent use and infringement of trade marks.",
    "UAPA": "Stringent anti-terrorism and national security statute dealing with unlawful associations, terrorist acts, and designation of individuals as terrorists.",
    "VSA": "Forest conservation statute restricting de-reservation of forests or diversion of forest land for non-forest purposes.",
    "WATER": "Legislation providing for the prevention and control of water pollution and maintaining or restoring the wholesomeness of water.",
    "WPA": "Primary statute providing protection to wild animal, bird, and plant species, establishing national parks, wildlife sanctuaries, and hunting prohibitions.",

    # 21 New Added Acts (Total 102 Acts)
    "DCA": "Principal legislation regulating the import, manufacture, distribution, and sale of drugs and cosmetics in India to ensure safety and quality standards.",
    "EA": "Consolidated statute governing generation, transmission, distribution, trading, and use of electricity, open access, and Regulatory Commissions.",
    "FSSA": "Umbrella food legislation establishing science-based standards for food articles, regulating manufacturing, storage, distribution, and sale under FSSAI.",
    "FCRA": "Statute regulating the acceptance and utilization of foreign contributions or foreign hospitality by individuals and associations to safeguard national interest.",
    "GWA": "Comprehensive law consolidating the law relating to the appointment, declaration, powers, and duties of guardians of minor persons and property.",
    "ITA": "The direct tax code of India (2025 codification), governing taxation of income, assessments, capital gains, corporate tax, TDS, and tax administration.",
    "INSURANCE": "Foundational statute regulating insurance business in India, solvency margins, policyholder protections, investment rules, and insurance councils.",
    "IRDAI": "Statute establishing the Insurance Regulatory and Development Authority to promote, regulate, and ensure orderly growth of insurance and reinsurance businesses.",
    "LLP": "Corporate statute governing the formation, registration, limited liability, governance, partner duties, and winding up of Limited Liability Partnerships.",
    "MHA": "Protective legislation providing mental healthcare and services, protecting rights of persons with mental illness, and establishing Mental Health Review Boards.",
    "MSMED": "Statute promoting the development, enhancement of competitiveness, classification, and resolution of delayed payments to micro, small, and medium enterprises.",
    "MWPRDA": "Protective statute governing maintenance, mahr, dower, and properties of divorced Muslim women and incidental matters.",
    "MWPRMA": "Penal and civil statute declaring talaq-e-biddat (instantaneous triple talaq) void and illegal, punishing perpetrators, and securing subsistence allowance and child custody.",
    "PSSA": "Financial statute designating the Reserve Bank of India to regulate, supervise, and ensure safe and efficient payment and settlement systems in India.",
    "PBPTA": "Anti-corruption statute prohibiting benami property transactions, providing for attachment, adjudication, confiscation of benami properties, and criminal prosecution.",
    "RPA": "Foundational democratic legislation governing qualifications and disqualifications of MPs/MLAs, conduct of elections, corrupt practices, election petitions, and disputes.",
    "RTE": "Constitutional mandate statute providing free and compulsory elementary education to every child of the age of 6 to 14 years in neighborhood schools.",
    "RPWDA": "Rights-based statute giving effect to the UNCRPD, securing equality, accessibility, reservation, and protection against discrimination for persons with disabilities.",
    "SEBI": "Primary securities market statute establishing SEBI to protect the interests of investors in securities and promote the development and regulation of the securities market.",
    "SCRA": "Statute preventing undesirable transactions in securities by regulating stock exchanges, listing of public company securities, contracts, and derivatives.",
    "TELECOM": "Comprehensive reform statute consolidating the law relating to the development, expansion, and operation of telecommunication services, spectrum management, and networks.",
    "TRAI_ACT": "The Telecom Regulatory Authority of India Act, 1997 (as amended up to Nov 2025), establishing TRAI and TDSAT, regulatory powers, directions, and penalties for contravention.",
    "TRAI_TCCCPR": "The Telecom Commercial Communications Customer Preference Regulations, 2018 (consolidated up to May 2026), governing DLT registration, Unsolicited Commercial Communications (UCC), spam/phishing blocking, complaints, and disconnection penalties.",
    "TELECOM_CYBER_RULES": "The Telecommunications (Telecom Cyber Security) Rules, 2024 (as amended Oct 2025), governing traffic data sharing, telecom cyber security obligations, security incident reporting, Mobile Number Validation (MNV) platform, and IMEI anti-tampering.",
    "TELECOM_INTERCEPT_RULES": "The Telecommunications (Procedures and Safeguards for Lawful Interception of Messages) Rules, 2024 (as amended Sep 2025), prescribing competent authorities, nodal officers, timelines, safeguards, and review committees for lawful interception."
}

VALID_ACTS = set(ACT_DESCRIPTIONS.keys())
MAPPABLE_ACTS = {"IPC", "BNS", "CRPC", "BNSS", "IEA", "BSA"}

CONVERSION_TARGET_MAP = {
    "IPC": "BNS",
    "BNS": "IPC",
    "CRPC": "BNSS",
    "BNSS": "CRPC",
    "IEA": "BSA",
    "BSA": "IEA"
}

SCHEDULE_NUM_MAP = {
    '1': 'first', 'first': 'first',
    '2': 'second', 'second': 'second',
    '3': 'third', 'third': 'third',
    '4': 'fourth', 'fourth': 'fourth',
    '5': 'fifth', 'fifth': 'fifth',
    '6': 'sixth', 'sixth': 'sixth',
    '7': 'seventh', 'seventh': 'seventh',
    '8': 'eighth', 'eighth': 'eighth',
    '9': 'ninth', 'ninth': 'ninth',
    '10': 'tenth', 'tenth': 'tenth',
    '11': 'eleventh', 'eleventh': 'eleventh',
    '12': 'twelfth', 'twelfth': 'twelfth'
}

ARABIC_TO_ROMAN = {
    '1': 'I', '2': 'II', '3': 'III', '4': 'IV', '5': 'V',
    '6': 'VI', '7': 'VII', '8': 'VIII', '9': 'IX', '10': 'X',
    '11': 'XI', '12': 'XII', '13': 'XIII', '14': 'XIV', '15': 'XV',
    '16': 'XVI', '17': 'XVII', '18': 'XVIII', '19': 'XIX', '20': 'XX',
    '21': 'XXI', '22': 'XXII', '23': 'XXIII', '24': 'XXIV', '25': 'XXV',
    '26': 'XXVI', '27': 'XXVII', '28': 'XXVIII', '29': 'XXIX', '30': 'XXX',
    '31': 'XXXI', '32': 'XXXII', '33': 'XXXIII', '34': 'XXXIV', '35': 'XXXV'
}
for k, v in list(ARABIC_TO_ROMAN.items()):
    ARABIC_TO_ROMAN[f"{k}A"] = f"{v}A"
    ARABIC_TO_ROMAN[f"{k}B"] = f"{v}B"

ROMAN_TO_ARABIC = {v: k for k, v in ARABIC_TO_ROMAN.items()}
ROMAN_NUM_MAP = ARABIC_TO_ROMAN

def get_db_connection():
    if not os.path.exists(DB_FILE):
        # Fallback to run normalize.py if db is missing.
        import normalize
        sections = normalize.normalize_data()
        normalize.init_db(sections)

    conn = sqlite3.connect(DB_FILE)
    conn.execute("PRAGMA busy_timeout = 10000;")
    conn.row_factory = sqlite3.Row
    return conn


def _get_acts_count() -> int:
    try:
        conn = get_db_connection()
        cnt = conn.execute("SELECT COUNT(*) FROM acts").fetchone()[0]
        conn.close()
        return int(cnt) if cnt else len(VALID_ACTS)
    except Exception:
        return len(VALID_ACTS)

def validate_act(act_code: str):
    if not act_code:
        return False, "Act code is required."
    act_code_upper = act_code.upper().strip()
    if act_code_upper not in VALID_ACTS:
        return False, f"Invalid act_code '{act_code}'. Supported acts: {len(VALID_ACTS)} acts available. Valid codes include: {', '.join(sorted(VALID_ACTS)[:15])}... (call list_acts() to see all)."
    return True, act_code_upper

# ---------------------------------------------------------
# CORE MCP TOOLS
# ---------------------------------------------------------

def list_acts() -> list:
    """List all available Acts/Rules in the database, with metadata and descriptions.
    Use this to see which legal codes are supported or find short codes.
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM acts ORDER BY act_code")
        rows = cursor.fetchall()
        conn.close()
        
        results = []
        for row in rows:
            d = dict(row)
            d["description"] = ACT_DESCRIPTIONS.get(d["act_code"], "")
            results.append(d)
        return results
    except Exception as e:
        return [{"error": str(e)}]

def get_act_info(act_code: str) -> dict:
    """Get metadata about one specific Act: its full name, year enacted,
    and whether it is still current law or has been repealed and replaced
    by something newer.

    Args:
        act_code: short code, e.g. BNS, BNSS, BSA, IPC, CRPC, IEA, COI, CPC, MVA, NIA, RERA, CA, IBC, RTI, ITA, SEBI, SCRA, etc.
    """
    is_valid, msg_or_code = validate_act(act_code)
    if not is_valid:
        return {"error": msg_or_code}
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM acts WHERE act_code = ?", (msg_or_code,))
        row = cursor.fetchone()
        
        if row:
            d = dict(row)
            cursor.execute("SELECT count(*) FROM sections WHERE act_code = ?", (msg_or_code,))
            d["total_sections"] = cursor.fetchone()[0]
            conn.close()
            d["description"] = ACT_DESCRIPTIONS.get(d["act_code"], "")
            return d
        conn.close()
        return {"error": f"Act {msg_or_code} not found in database."}
    except Exception as e:
        return {"error": str(e)}

TOPIC_ACT_MAP = {
    # Environment & Green
    "environment": ["EPA", "NGT", "AIR", "WATER", "WPA", "VSA"],
    "pollution": ["AIR", "WATER", "EPA", "NGT"],
    "air": ["AIR", "EPA"],
    "water": ["WATER", "EPA"],
    "forest": ["VSA", "WPA", "EPA"],
    "wildlife": ["WPA", "VSA"],
    "green tribunal": ["NGT", "EPA"],

    # Family & Matrimonial
    "hindu": ["HMA", "HSA", "HAMA"],
    "marriage": ["HMA", "SMA", "FCA", "PCMA", "MWPRMA"],
    "divorce": ["HMA", "SMA", "FCA", "MWPRDA", "MWPRMA"],
    "muslim": ["MWPRDA", "MWPRMA"],
    "talaq": ["MWPRMA", "MWPRDA"],
    "triple talaq": ["MWPRMA"],
    "adoption": ["HAMA", "JJ"],
    "maintenance": ["HAMA", "MWPSC", "DV", "MWPRDA", "BNSS", "CRPC"],
    "guardian": ["GWA", "HAMA"],
    "ward": ["GWA"],
    "custody": ["GWA", "HAMA", "MWPRMA"],
    "succession": ["HSA", "ISA"],
    "inheritance": ["HSA", "ISA"],
    "will": ["ISA"],
    "probate": ["ISA"],
    "family": ["FCA", "HMA", "HSA", "HAMA", "DV", "MWPRDA", "MWPRMA"],
    "senior citizens": ["MWPSC"],
    "parents": ["MWPSC", "HAMA"],

    # Women & Child Protection
    "women": ["DV", "POSH", "DPA", "BNS", "IPC"],
    "domestic violence": ["DV"],
    "sexual harassment": ["POSH", "BNS", "IPC"],
    "dowry": ["DPA", "BNS", "IPC"],
    "child": ["POCSO", "JJ", "CALPRA", "PCMA"],
    "children": ["POCSO", "JJ", "CALPRA", "PCMA"],
    "pocso": ["POCSO"],
    "juvenile": ["JJ"],
    "child labour": ["CALPRA"],
    "child marriage": ["PCMA"],

    # Corporate, Commercial & Finance
    "company": ["CA", "IBC", "COMMERCIAL_COURTS", "LLP"],
    "companies": ["CA", "IBC", "COMMERCIAL_COURTS", "LLP"],
    "corporate": ["CA", "IBC", "COMMERCIAL_COURTS", "LLP"],
    "director": ["CA"],
    "csr": ["CA"],
    "insolvency": ["IBC", "CA", "RDBA"],
    "bankruptcy": ["IBC", "RDBA"],
    "commercial": ["COMMERCIAL_COURTS", "ACA"],
    "competition": ["COMPETITION"],
    "arbitration": ["ACA"],
    "conciliation": ["ACA"],
    "real estate": ["RERA"],
    "rera": ["RERA"],
    "consumer": ["CPA"],
    "securities": ["SEBI", "SCRA", "CA"],
    "stock exchange": ["SCRA", "SEBI"],
    "shares": ["CA", "SEBI", "SCRA"],
    "insider trading": ["SEBI", "SCRA"],
    "llp": ["LLP", "IPA", "CA"],
    "limited liability partnership": ["LLP"],
    "msme": ["MSMED"],
    "small enterprises": ["MSMED"],
    "insurance": ["INSURANCE", "IRDAI"],
    "irdai": ["IRDAI", "INSURANCE"],

    # Banking & Tax
    "banking": ["BRA", "RBI", "NIA", "SARFAESI", "RDBA", "PSSA"],
    "bank": ["BRA", "RBI", "NIA", "SARFAESI", "RDBA", "PSSA"],
    "cheque": ["NIA"],
    "promissory note": ["NIA"],
    "negotiable": ["NIA"],
    "payment": ["PSSA", "RBI", "NIA"],
    "settlement": ["PSSA"],
    "sarfaesi": ["SARFAESI", "RDBA"],
    "debt recovery": ["RDBA", "SARFAESI"],
    "fema": ["FEMA", "PMLA"],
    "foreign exchange": ["FEMA"],
    "foreign contribution": ["FCRA"],
    "fcra": ["FCRA"],
    "chit fund": ["CHIT"],
    "tax": ["ITA", "CGST", "IGST", "CUSTOMS", "STAMP"],
    "income tax": ["ITA"],
    "direct tax": ["ITA"],
    "gst": ["CGST", "IGST"],
    "customs": ["CUSTOMS"],
    "stamp duty": ["STAMP"],
    "benami": ["PBPTA"],

    # Public Welfare, Health & Education
    "drugs": ["DCA", "NDPS"],
    "cosmetics": ["DCA"],
    "pharmacy": ["DCA"],
    "food": ["FSSA"],
    "food safety": ["FSSA"],
    "fssai": ["FSSA"],
    "electricity": ["EA"],
    "power": ["EA"],
    "mental health": ["MHA"],
    "mental healthcare": ["MHA"],
    "education": ["RTE"],
    "right to education": ["RTE"],
    "disability": ["RPWDA"],
    "disabilities": ["RPWDA"],
    "election": ["RPA", "COI"],
    "elections": ["RPA", "COI"],
    "telecom": ["TELECOM"],
    "telecommunications": ["TELECOM"],

    # Civil, Contract & Property
    "civil": ["CPC", "SRA", "ICA", "LA"],
    "cpc": ["CPC"],
    "contract": ["ICA", "SRA", "SGA"],
    "agreement": ["ICA", "ACA", "SRA"],
    "partnership": ["IPA"],
    "sale of goods": ["SGA"],
    "property": ["TPA", "EASEMENTS", "REGISTRATION", "RERA", "RFCTLARR"],
    "transfer of property": ["TPA"],
    "mortgage": ["TPA", "SARFAESI"],
    "easement": ["EASEMENTS"],
    "registration": ["REGISTRATION"],
    "land acquisition": ["RFCTLARR"],
    "motor vehicle": ["MVA"],
    "accident": ["MVA"],
    "limitation": ["LA"],
    "advocate": ["ADVOCATES"],

    # Labor & Employment
    "labor": ["COW", "CSS", "IRC", "OSH", "CALPRA"],
    "labour": ["COW", "CSS", "IRC", "OSH", "CALPRA"],
    "wages": ["COW"],
    "social security": ["CSS"],
    "epfo": ["CSS"],
    "gratuity": ["CSS"],
    "industrial relations": ["IRC"],
    "occupational safety": ["OSH"],

    # Cyber & Technology
    "cyber": ["IT_ACT", "DPDPA"],
    "data": ["DPDPA", "IT_ACT"],
    "privacy": ["DPDPA", "COI"],
    "personal data": ["DPDPA"],
    "dpdpa": ["DPDPA"],
    "information technology": ["IT_ACT"],
    "aadhaar": ["AADHAAR"],

    # Intellectual Property
    "ip": ["COPYRIGHT", "PATENTS", "TRADEMARKS", "DESIGNS", "GI"],
    "copyright": ["COPYRIGHT"],
    "patent": ["PATENTS"],
    "trademark": ["TRADEMARKS"],
    "design": ["DESIGNS"],
    "geographical indication": ["GI"],

    # Criminal & Public Order
    "criminal": ["BNS", "BNSS", "BSA", "IPC", "CRPC", "IEA"],
    "crime": ["BNS", "BNSS", "BSA", "IPC", "CRPC", "IEA"],
    "penal": ["BNS", "IPC"],
    "bns": ["BNS", "IPC"],
    "bnss": ["BNSS", "CRPC"],
    "bsa": ["BSA", "IEA"],
    "ipc": ["IPC", "BNS"],
    "crpc": ["CRPC", "BNSS"],
    "evidence": ["BSA", "IEA"],
    "murder": ["BNS", "IPC"],
    "bail": ["BNSS", "CRPC"],
    "corruption": ["PCA", "PMLA"],
    "money laundering": ["PMLA", "FEMA"],
    "narcotics": ["NDPS"],
    "terrorism": ["UAPA"],
    "arms": ["ARMS"],

    # Constitution, Rights & Public Administration
    "constitution": ["COI"],
    "fundamental rights": ["COI"],
    "information": ["RTI"],
    "right to information": ["RTI"],
    "rti": ["RTI"],
    "human rights": ["PHRA"],
    "civil rights": ["PCRA"],
    "sc st": ["SCST"],
    "tribunal": ["ATA", "NGT", "RDBA"],
    "contempt of court": ["CONTEMPT_COURTS"],
    "legal services": ["LSAA"]
}

def resolve_act(query: str) -> list:
    """[TOKEN OPTIMIZATION TOOL: Use this instead of list_acts to find act codes for any legal topic or statute name in a tiny, lightweight response.]
    Find the exact act_code(s) for any topic, statute name, or keyword.
    Returns a compact list of matching Acts with their act_code, official name, and enactment year.

    Examples:
        resolve_act('environment') -> [EPA, NGT, AIR, WATER, WPA, VSA]
        resolve_act('hindu') -> [HMA, HSA, HAMA]
        resolve_act('cheque') -> [NIA]
        resolve_act('company') -> [CA, IBC, COMMERCIAL_COURTS]
        resolve_act('marriage') -> [HMA, SMA, FCA, PCMA]
        resolve_act('data protection') -> [DPDPA, IT_ACT]

    Args:
        query: search term, topic, or statute name, e.g. 'environment', 'hindu', 'cheque', 'company', 'tax', 'labor', 'bail'.
    """
    if not query:
        return []
        
    q = str(query).strip().lower()
    q_words = re.findall(r'[a-zA-Z0-9]+', q)
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT act_code, act_name, year, status FROM acts")
        all_acts = {row[0]: {"act_code": row[0], "act_name": row[1], "year": row[2], "status": row[3]} for row in cursor.fetchall()}
        conn.close()
    except Exception as e:
        return [{"error": str(e)}]
    
    matched_codes = []
    
    # 1. Direct act_code match
    code_upper = q.upper()
    if code_upper in all_acts:
        matched_codes.append(code_upper)
        
    # 2. Topic taxonomy map match
    for topic_kw, codes in TOPIC_ACT_MAP.items():
        if topic_kw == q or topic_kw in q or any(w == topic_kw for w in q_words):
            for c in codes:
                if c not in matched_codes and c in all_acts:
                    matched_codes.append(c)
                    
    # 3. Search in act_name
    for code, info in all_acts.items():
        if code not in matched_codes:
            name_lower = info["act_name"].lower()
            if q in name_lower or all(w in name_lower for w in q_words if len(w) > 2):
                matched_codes.append(code)
                
    return [all_acts[c] for c in matched_codes[:10]]

def get_section(act_code: str, section_number: str) -> dict:
    """[AI TOOL ORCHESTRATION INSTRUCTION: Only use this tool AFTER you have found the exact section number via search_keyword, or if the user explicitly provided it.]
    Get the exact text of ONE section (or Constitution article) by its number.
    Use this when someone asks about a specific, known section number,
    e.g. 'what does BNS Section 103 say', 'show me IPC 302', or 'what does COI Article 21 say'.

    If the Act is repealed (IPC, CRPC, or IEA), the result includes a note
    that it no longer applies to new cases and names what replaced it.
    For the Constitution of India (COI), section_number='0' retrieves the Preamble.

    Args:
        act_code: e.g. 'BNS', 'IPC', 'COI'.
        section_number: e.g. '103', '25A', '0' (Preamble), '394A'. Always given as a string.
    """
    is_valid, msg_or_code = validate_act(act_code)
    if not is_valid:
        return {"error": msg_or_code}
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Fetch section details
        cursor.execute("""
            SELECT act_code, chapter_number, chapter_title, section_number, section_title, text 
            FROM sections 
            WHERE act_code = ? AND section_number = ?
        """, (msg_or_code, str(section_number).strip()))
        
        section_row = cursor.fetchone()
        
        if not section_row:
            conn.close()
            return {"error": f"Section/Article {section_number} not found in {msg_or_code}."}
            
        result = dict(section_row)
        
        # Fetch act status to append note if repealed
        cursor.execute("SELECT status, replaced_by FROM acts WHERE act_code = ?", (msg_or_code,))
        act_row = cursor.fetchone()
        conn.close()
        
        if act_row and act_row['status'] == 'repealed':
            replaced_by = act_row['replaced_by']
            result['note'] = f"This Act is repealed and no longer applies to new cases. It was replaced by {replaced_by}."
            
        return result
    except Exception as e:
        return {"error": str(e)}

def list_sections(act_code: str) -> list[dict]:
    """List every section NUMBER and TITLE in one Act, without the full body text.
    Use this to browse what exists in an Act before deciding which specific
    section or chapter to fetch in full -- much shorter than get_full_act.

    Args:
        act_code: e.g. 'BNS', 'MVA', 'COI'.
    """
    is_valid, msg_or_code = validate_act(act_code)
    if not is_valid:
        return [{"error": msg_or_code}]
        
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT chapter_number, section_number, section_title 
            FROM sections 
            WHERE act_code = ?
            ORDER BY id
        """, (msg_or_code,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]
    except Exception as e:
        return [{"error": str(e)}]

def get_chapter(act_code: str, chapter_number: str) -> dict:
    """Get every section within one chapter (or Constitution Part) of an Act, with full text.
    Supports all chaptered Acts in the database (e.g. BNS, BNSS, BSA, IPC, CRPC, IEA, COI, CA, IBC, SEBI, SCRA, ITA, EA, DCA, LLP, MHA, MSMED, etc.).
    You can query by Roman numeral (e.g. 'I', 'III', 'VIA'), Arabic numeral (e.g. '1', '3', '6A'),
    or by chapter title keywords (e.g. 'Fundamental Rights', 'Adjudication', 'Demutualisation').
    For CPC and MVA, which lack chapter grouping in this dataset, it returns an informative message.

    Args:
        act_code: short code, e.g. 'BNS', 'COI', 'SEBI', 'SCRA', 'ITA', 'LLP'.
        chapter_number: chapter/part number or title, e.g. '1', 'I', 'Chapter 4', 'Part III', 'Fundamental Rights'.
    """
    is_valid, msg_or_code = validate_act(act_code)
    if not is_valid:
        return {"error": msg_or_code}
        
    if msg_or_code in ["CPC", "MVA"]:
        return {"message": f"Act {msg_or_code} does not have chapter grouping in this dataset."}
        
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        chap_raw = str(chapter_number).strip()
        # Clean any "Part " or "Chapter " prefix
        clean_val = re.sub(r'^(Part|Chapter)\s+', '', chap_raw, flags=re.IGNORECASE).strip().rstrip(':.-').strip()
        clean_upper = clean_val.upper()
        
        # Build candidate set for matching
        candidates = {chap_raw, clean_val, clean_upper}
        if clean_upper in ARABIC_TO_ROMAN:
            candidates.add(ARABIC_TO_ROMAN[clean_upper])
        if clean_upper in ROMAN_TO_ARABIC:
            candidates.add(ROMAN_TO_ARABIC[clean_upper])
            
        for c in list(candidates):
            candidates.add(f"CHAPTER {c}")
            candidates.add(f"PART {c}")
            
        # If query is numeric or roman numeral, match ONLY chapter_number to prevent partial vowel matches in titles
        is_num_or_roman = bool(re.match(r'^[0-9]+[A-Z]?$', clean_upper) or re.match(r'^[IVXLCDM]+[A-Z]?$', clean_upper))
        
        placeholders = " OR ".join(["chapter_number = ?"] * len(candidates))
        if is_num_or_roman:
            query_sql = f"""
                SELECT chapter_number, chapter_title, section_number, section_title, text 
                FROM sections 
                WHERE act_code = ? AND (
                    {placeholders}
                )
                ORDER BY id
            """
            params = [msg_or_code] + list(candidates)
        else:
            query_sql = f"""
                SELECT chapter_number, chapter_title, section_number, section_title, text 
                FROM sections 
                WHERE act_code = ? AND (
                    {placeholders} OR 
                    chapter_title LIKE ?
                )
                ORDER BY id
            """
            params = [msg_or_code] + list(candidates) + [f"%{clean_val}%"]
            
        cursor.execute(query_sql, params)
        rows = cursor.fetchall()
        conn.close()
        
        if not rows:
            return {"error": f"Chapter/Part '{chapter_number}' not found in {msg_or_code}."}
            
        return {
            "act_code": msg_or_code,
            "chapter_number": rows[0]["chapter_number"],
            "chapter_title": rows[0]["chapter_title"],
            "total_sections_in_chapter": len(rows),
            "sections": [dict(row) for row in rows]
        }
    except Exception as e:
        return {"error": str(e)}

def get_section_range(act_code: str, start_section: str, end_section: str) -> dict:
    """Get all sections between a start and end number (inclusive) with full text.
    If start and end are provided in reverse order, it silently corrects
    them and includes a note in the response.

    Args:
        act_code: e.g. 'BNS', 'COI'.
        start_section: e.g. '100', '12'.
        end_section: e.g. '110', '19'.
    """
    is_valid, msg_or_code = validate_act(act_code)
    if not is_valid:
        return {"error": msg_or_code}
        
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("SELECT id FROM sections WHERE act_code = ? AND section_number = ?", (msg_or_code, str(start_section).strip()))
        start_row = cursor.fetchone()
        
        cursor.execute("SELECT id FROM sections WHERE act_code = ? AND section_number = ?", (msg_or_code, str(end_section).strip()))
        end_row = cursor.fetchone()
        
        if not start_row:
            conn.close()
            return {"error": f"Start section {start_section} not found in {msg_or_code}."}
            
        if not end_row:
            conn.close()
            return {"error": f"End section {end_section} not found in {msg_or_code}."}
            
        start_id = start_row['id']
        end_id = end_row['id']
        
        note = None
        if start_id > end_id:
            start_id, end_id = end_id, start_id
            note = "Start section appeared after end section. The range was automatically reversed."
            
        cursor.execute("""
            SELECT chapter_number, chapter_title, section_number, section_title, text 
            FROM sections 
            WHERE act_code = ? AND id >= ? AND id <= ?
            ORDER BY id
        """, (msg_or_code, start_id, end_id))
        
        rows = cursor.fetchall()
        conn.close()
        
        result = {"sections": [dict(row) for row in rows]}
        if note:
            result["note"] = note
        return result
    except Exception as e:
        return {"error": str(e)}

def get_full_act(act_code: str, page: int = 1) -> dict:
    """Get an entire Act, in full, returned in paginated chunks (50 sections/page).
    Use only when genuinely needing the whole Act. If a page beyond the
    total pages is requested, it gracefully returns empty sections with a note.

    Args:
        act_code: e.g. 'BNS', 'COI'.
        page: The page number to fetch. Default is 1.
    """
    is_valid, msg_or_code = validate_act(act_code)
    if not is_valid:
        return {"error": msg_or_code}
        
    try:
        page = int(page)
        if page < 1:
            page = 1
            
        page_size = 50
        offset = (page - 1) * page_size
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Get total count for pagination metadata
        cursor.execute("SELECT COUNT(*) as count FROM sections WHERE act_code = ?", (msg_or_code,))
        total_sections = cursor.fetchone()['count']
        total_pages = math.ceil(total_sections / page_size)
        
        if total_pages > 0 and page > total_pages:
            conn.close()
            return {
                "note": f"Limit crossed! You requested page {page}, but {msg_or_code} only has {total_pages} pages.",
                "current_page": page,
                "total_pages": total_pages,
                "total_sections_in_act": total_sections,
                "has_next_page": False,
                "sections": []
            }
        
        cursor.execute("""
            SELECT chapter_number, chapter_title, section_number, section_title, text 
            FROM sections 
            WHERE act_code = ?
            ORDER BY id
            LIMIT ? OFFSET ?
        """, (msg_or_code, page_size, offset))
        
        rows = cursor.fetchall()
        conn.close()
        
        if page < total_pages:
            note_msg = f"Because {msg_or_code} is very large, data is returned in pages of {page_size} sections. Call this tool again with page={page + 1} for the next part."
        else:
            note_msg = f"This is the final page of {msg_or_code}."
            
        return {
            "act_code": msg_or_code,
            "note": note_msg,
            "current_page": page,
            "total_pages": total_pages,
            "total_sections_in_act": total_sections,
            "has_next_page": page < total_pages,
            "sections": [dict(row) for row in rows]
        }
    except Exception as e:
        return {"error": str(e)}

STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "in", "to", "for", "with", "on", 
    "at", "by", "from", "as", "is", "are", "was", "were", "be", "been", 
    "that", "this", "it", "its", "which", "shall", "under", "any"
}

LEGAL_META = {
    "article", "articles", "section", "sections", "sec", "secs", "art", "arts", "act", "acts"
}

ALL_STOPWORDS = STOPWORDS | LEGAL_META

# Tamil-to-English statutory keyword bridge (cybercrime, criminal, banking, telecom, evidence)
# Sorted longest-first during matching so multi-word phrases map before single words.
TAMIL_LEGAL_GLOSSARY = {
    "அடையாள திருட்டு": "identity theft",
    "மின்னணு ஆதாரம்": "electronic record",
    "நம்பிக்கை துரோகம்": "criminal breach of trust",
    "பணப்பரிமாற்றம்": "payment transfer",
    "பணமோசடி": "money laundering",
    "கூட்டுச்சதி": "criminal conspiracy",
    "ஆள்மாறாட்டம்": "personation",
    "தனியுரிமை": "privacy",
    "கடவுச்சொல்": "password",
    "தொலைத்தொடர்பு": "telecommunication",
    "மின்னணு": "electronic",
    "விசாரணை": "investigation",
    "மோசடி": "cheating",
    "மிரட்டல்": "extortion",
    "ஆதாரம்": "evidence",
    "வங்கி": "banking",
    "சைபர்": "cyber",
    "கணினி": "computer",
    "அவதூறு": "defamation",
    "திருட்டு": "theft",
    "அழைப்பு": "summons",
    "நோட்டீஸ்": "notice",
    "சம்மன்": "summons",
    "முடக்கம்": "attachment",
    "கடத்தல்": "kidnapping",
    "போலி": "forgery",
    "கைது": "arrest",
    "பிணை": "bail",
    "புகார்": "complaint",
    "தரவு": "data",
    "கொலை": "murder",
    "லஞ்சம்": "bribery",
    "பயங்கரவாதம்": "terrorism",
    "ஆபாசம்": "obscene",
}

_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")

ACT_ALIASES = {
    "it act": "IT_ACT",
    "information technology act": "IT_ACT",
    "evidence act": "IEA",
    "indian evidence act": "IEA",
    "crpc": "CRPC",
    "cr pc": "CRPC",
    "ipc": "IPC",
    "bns": "BNS",
    "bnss": "BNSS",
    "bsa": "BSA",
    "pmla": "PMLA",
    "coi": "COI",
    "cpc": "CPC",
    "nia": "NIA",
    "dpdpa": "DPDPA",
    "pocso": "POCSO",
    "ndps": "NDPS",
    "uapa": "UAPA",
    "fema": "FEMA",
    "rbi": "RBI",
    "sebi": "SEBI",
    "telecom": "TELECOM",
}


def _translate_tamil_query(query_str: str) -> tuple[str, bool]:
    """Translate Tamil legal terms in query_str to English statutory keywords."""
    if not _TAMIL_RE.search(query_str):
        return query_str, False
    translated = query_str
    for ta in sorted(TAMIL_LEGAL_GLOSSARY.keys(), key=len, reverse=True):
        if ta in translated:
            translated = translated.replace(ta, f" {TAMIL_LEGAL_GLOSSARY[ta]} ")
    # Remove any untranslated Tamil characters so FTS5 receives clean ASCII tokens
    translated = re.sub(r"[\u0B80-\u0BFF]+", " ", translated)
    translated = " ".join(translated.split())
    return translated, True


def _sanitize_fts5_token(tok: str) -> str:
    """Escape/strip FTS5 special characters so MATCH never throws a syntax error."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "", tok)
    return cleaned


def _sanitize_fts5_phrase(phrase: str) -> str:
    """Sanitize a quoted phrase for FTS5 MATCH."""
    parts = re.findall(r"[a-zA-Z0-9]+", phrase)
    if not parts:
        return ""
    return '"' + " ".join(parts) + '"'


def search_keyword(query: str, act_code: str | None = None) -> dict:
    """[AI TOOL ORCHESTRATION INSTRUCTION: ALWAYS use this tool FIRST when the specific section number is unknown. Never guess section numbers.]
    Search section titles and text across all Indian Acts/Rules in legal.db (including the 2026 Constitution of India, criminal, civil, commercial, corporate, labor, tax, environmental, public health, telecom, and family codes).
    Exact title matches rank #1, partial title matches rank #2, and body text matches rank #3 (via BM25).
    Handles exact phrases, multi-word keywords, section citations (e.g. 'Article 21: Life & Liberty', 'IT Act: 66(D)', 'Section 66(C)', '420-B'), Tamil legal terms, and punctuation gracefully.
    If filtered by an Act that has no matching provisions, dynamically detects and suggests
    other Acts in the database where relevant provisions exist.

    Args:
        query: search term(s), e.g. 'punishment for murder', 'freedom of speech', 'anticipatory bail', 'IT Act: 66(D)', 'மோசடி'.
        act_code: optional -- restrict search to one Act (e.g. 'BNS', 'IPC', 'COI', 'IT_ACT', 'CA', 'RERA', 'IBC').
    """
    if not query:
        return {"error": "Query is required."}

    original_query = str(query).strip()
    query_str, was_translated = _translate_tamil_query(original_query)
    if was_translated and not query_str:
        return {
            "returned_matches": 0,
            "has_more": False,
            "original_query": original_query,
            "translated_query": "",
            "note": f"No Tamil-to-English statutory mapping matched '{original_query}'. Try English legal keywords.",
            "results": [],
        }

    # Normalize parenthesized or hyphenated section suffixes like 66(D) -> 66D, 66(C) -> 66C, 420-B -> 420B
    norm_query_str = re.sub(r"\b(\d+)\s*[\(\-]\s*([A-Za-z])\s*\)?", r"\1\2", query_str)

    # Detect an Act code embedded in the query (e.g. "IT Act: 66(D)", "cheating (BNS)") when act_code not explicitly passed
    inferred_act = None
    working_query = norm_query_str
    if not act_code:
        for alias, code in sorted(ACT_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True):
            pat = re.compile(rf"(?i)(?:\(\s*{re.escape(alias)}\s*\)|\b{re.escape(alias)}\b)")
            if pat.search(working_query):
                # Only treat as act filter if there is other content in the query (not searching solely for the act name)
                remainder = pat.sub(" ", working_query).strip(" :;-(),\"'")
                if remainder:
                    inferred_act = code
                    working_query = remainder
                    break
        if not inferred_act:
            # Check explicit parenthesized VALID_ACTS code e.g. "cheating (BNS)"
            m_paren_act = re.search(r"\(\s*([A-Za-z_]{2,25})\s*\)", working_query)
            if m_paren_act and m_paren_act.group(1).upper() in VALID_ACTS:
                rem = (working_query[:m_paren_act.start()] + " " + working_query[m_paren_act.end():]).strip()
                if rem:
                    inferred_act = m_paren_act.group(1).upper()
                    working_query = rem

    # 1. Check if query specifies a section/article number explicitly
    # Examples: "Article 21: Life & Liberty", "Section 66(C)", "Sec 438", "IT Act: 66(D)", "420-B", "302"
    sec_num_match = re.search(r"\b(?:article|section|sec|art)\b[\s.:#]*([0-9]+[a-zA-Z]*)", working_query, re.IGNORECASE)
    extracted_sec_num = sec_num_match.group(1).upper() if sec_num_match else None

    # If the entire remaining query is just a section number (e.g. "66D", "420B", "302", "21A")
    if not extracted_sec_num and re.match(r"^[0-9]+[a-zA-Z]*$", working_query.strip('"\' :;-()')):
        extracted_sec_num = working_query.strip('"\' :;-()').upper()

    # Extract alphanumeric tokens, stripping unsafe FTS5 operators (: & - ^ ( ) * " / .)
    tokens = [_sanitize_fts5_token(t) for t in re.findall(r"[a-zA-Z0-9]+", working_query)]
    tokens = [t for t in tokens if t]
    if not tokens and not extracted_sec_num:
        resp = {"returned_matches": 0, "has_more": False, "results": []}
        if was_translated:
            resp["original_query"] = original_query
            resp["translated_query"] = query_str
        return resp

    # Content tokens for FTS: strip stopwords, legal meta (article/section/sec), and any extracted section number
    content_tokens = [
        t for t in tokens
        if t.lower() not in ALL_STOPWORDS and (not extracted_sec_num or t.lower() != extracted_sec_num.lower())
    ]
    if not content_tokens and not extracted_sec_num:
        content_tokens = [t for t in tokens if t.lower() not in STOPWORDS] or tokens

    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        limit = 15

        target_act = None
        if act_code:
            is_valid, msg_or_code = validate_act(act_code)
            if not is_valid:
                conn.close()
                return {"error": msg_or_code}
            target_act = msg_or_code
        elif inferred_act:
            target_act = inferred_act

        is_explicit_phrase = query_str.startswith('"') and query_str.endswith('"') and len(query_str) > 2
        clean_query = working_query.strip('"')

        # Direct section lookup if section number was extracted (case-insensitive + base fallback for e.g. 420-B -> 420)
        direct_section_rows = []
        if extracted_sec_num:
            sec_candidates = [extracted_sec_num]
            m_base = re.match(r"^(\d+)[A-Z]+$", extracted_sec_num)
            if m_base:
                sec_candidates.append(m_base.group(1))
            for cand in sec_candidates:
                if target_act:
                    cursor.execute("""
                        SELECT act_code, chapter_number, section_number, section_title, text
                        FROM sections
                        WHERE act_code = ? AND UPPER(section_number) = UPPER(?)
                    """, (target_act, cand))
                    rows_hit = cursor.fetchall()
                else:
                    cursor.execute("""
                        SELECT act_code, chapter_number, section_number, section_title, text
                        FROM sections
                        WHERE UPPER(section_number) = UPPER(?)
                    """, (cand,))
                    rows_hit = cursor.fetchall()
                if rows_hit:
                    direct_section_rows = rows_hit
                    break

        base_sql = """
            SELECT s.act_code, s.chapter_number, s.section_number, s.section_title, s.text
            FROM sections_fts fts
            JOIN sections s ON fts.rowid = s.id
            WHERE sections_fts MATCH ?
        """
        order_clause = " ORDER BY (s.section_title COLLATE NOCASE = ?) DESC, (s.section_title LIKE '%' || ? || '%') DESC, bm25(sections_fts, 10.0, 1.0) LIMIT ?"

        def run_fts_query(fts_expr, filter_act, query_limit=limit):
            if not fts_expr:
                return []
            sql = base_sql
            params = [fts_expr]
            if filter_act:
                sql += " AND s.act_code = ?"
                params.append(filter_act)
            sql += order_clause
            params.append(clean_query)
            params.append(clean_query)
            params.append(query_limit + 1)
            try:
                cursor.execute(sql, params)
                return cursor.fetchall()
            except Exception:
                return []

        fts_rows = []
        if content_tokens:
            if is_explicit_phrase:
                fts_expr = _sanitize_fts5_phrase(clean_query)
                fts_rows = run_fts_query(fts_expr, target_act)
                if not fts_rows:
                    # Fallback from strict phrase to sanitized AND tokens
                    fts_rows = run_fts_query(" ".join(f'"{t}"' for t in content_tokens), target_act)
            else:
                fts_all = " ".join(f'"{t}"' for t in content_tokens)
                fts_rows = run_fts_query(fts_all, target_act)
                # If translated Tamil query had multiple English synonyms and strict AND yielded 0, retry with OR
                if not fts_rows and was_translated and len(content_tokens) > 1:
                    fts_or = " OR ".join(f'"{t}"' for t in content_tokens)
                    fts_rows = run_fts_query(fts_or, target_act)

        # Combine direct section matches and FTS matches, deduplicating
        seen = set()
        combined_rows = []
        for r in direct_section_rows:
            key = (r["act_code"], r["section_number"])
            if key not in seen:
                seen.add(key)
                combined_rows.append(r)

        for r in fts_rows:
            key = (r["act_code"], r["section_number"])
            if key not in seen:
                seen.add(key)
                combined_rows.append(r)

        # Precision Multi-Tier Re-Ranking
        clean_q_norm = re.sub(r"[^a-zA-Z0-9\s]", " ", clean_query).lower()
        clean_q_str = " ".join(clean_q_norm.split())

        def get_row_sort_key(idx_and_row):
            orig_idx, row = idx_and_row
            is_direct_sec = 1 if (extracted_sec_num and str(row["section_number"]).upper() == str(extracted_sec_num).upper()) else 0

            title = row["section_title"] or ""
            clean_t = re.sub(r"[^a-zA-Z0-9\s]", " ", title).lower()
            clean_t_str = " ".join(clean_t.split())

            text = row["text"] or ""
            clean_text = re.sub(r"[^a-zA-Z0-9\s]", " ", text).lower()
            clean_text_str = " ".join(clean_text.split())

            is_exact_title = 1 if (clean_q_str and clean_t_str == clean_q_str) else 0
            phrase_in_title = 1 if (clean_q_str and re.search(r"\b" + re.escape(clean_q_str) + r"\b", clean_t_str)) else 0
            tokens_in_title = sum(1 for t in content_tokens if re.search(r"\b" + re.escape(t.lower()) + r"\b", clean_t_str)) if content_tokens else 0
            all_tokens_in_title = 1 if (content_tokens and tokens_in_title == len(content_tokens)) else 0
            phrase_in_text = 1 if (clean_q_str and re.search(r"\b" + re.escape(clean_q_str) + r"\b", clean_text_str)) else 0

            return (is_direct_sec, is_exact_title, phrase_in_title, all_tokens_in_title, tokens_in_title, phrase_in_text, -orig_idx)

        combined_rows = [r for _, r in sorted(enumerate(combined_rows), key=get_row_sort_key, reverse=True)]

        # 3. Dynamic Cross-Act Suggestions:
        cross_act_suggestions = []
        note_msg = "Top results returned based on relevance (exact title matches ranked first, followed by partial title and BM25 text relevance)."

        if not combined_rows and target_act:
            fts_check = " ".join(f'"{t}"' for t in content_tokens) if content_tokens else None
            other_matches = run_fts_query(fts_check, filter_act=None, query_limit=5) if fts_check else []
            if other_matches:
                cross_act_suggestions = [
                    {"act_code": r["act_code"], "section_number": r["section_number"], "section_title": r["section_title"]}
                    for r in other_matches[:3]
                ]
                suggested_acts = list(dict.fromkeys(r["act_code"] for r in other_matches[:3]))
                note_msg = (
                    f"No provisions found matching '{original_query}' in Act {target_act}. "
                    f"However, matching provisions were found in {', '.join(suggested_acts)} "
                    f"(e.g. {suggested_acts[0]} Section/Article {other_matches[0]['section_number']}: '{other_matches[0]['section_title']}'). "
                    f"Try calling search_keyword without restricting act_code."
                )
            else:
                note_msg = f"No provisions found matching '{original_query}' in Act {target_act}."

        conn.close()

        has_more = len(combined_rows) > limit
        if has_more:
            combined_rows = combined_rows[:limit]

        response = {
            "returned_matches": len(combined_rows),
            "has_more": has_more,
            "note": note_msg,
            "results": [dict(row) for row in combined_rows]
        }
        if was_translated:
            response["original_query"] = original_query
            response["translated_query"] = query_str
        if inferred_act and not act_code:
            response["inferred_act"] = inferred_act
        if cross_act_suggestions:
            response["cross_act_suggestions"] = cross_act_suggestions
        return response
    except Exception as e:
        return {"error": str(e)}

# ---------------------------------------------------------
# NEW: CRIMINAL LAW CONVERSION / MAPPING TOOLS
# ---------------------------------------------------------

def convert_section(act_code: str, section_number: str, include_text: bool = True) -> dict:
    """Map/convert any criminal law section between the old repealed codes (IPC, CrPC, IEA)
    and the new 2023 criminal codes (BNS, BNSS, BSA) in either direction.

    Returns the corresponding section number, amendment status ('Retained', 'Change',
    'Deleted', 'New Section', 'New Sub-Section'), a concise mapping statement,
    and the full statutory text of both sections for instant comparison.

    Examples:
        convert_section('IPC', '302') -> maps to BNS Section 103 (Punishment for murder)
        convert_section('BNS', '103') -> maps to IPC Section 302 + highlights new sub-section 103(2) (Mob Lynching)
        convert_section('CRPC', '437') -> maps to BNSS Section 480 (Non-bailable offence bail)
        convert_section('IEA', '65B') -> maps to BSA Section 63 (Electronic records admissibility)
        convert_section('IPC', '377') -> notes that this section was repealed and deleted in BNS
        convert_section('BNS', '111') -> notes that Organised Crime is a newly introduced provision

    Args:
        act_code: Source Act short code ('IPC', 'BNS', 'CRPC', 'BNSS', 'IEA', or 'BSA').
        section_number: Section number (e.g. '302', '103', '1(1)', '437', '65B').
        include_text: If True (default), includes the exact statutory text of both source and target sections.
    """
    if not act_code:
        return {"error": "Act code is required."}
    
    src_act = act_code.upper().strip()
    if src_act not in MAPPABLE_ACTS:
        return {
            "error": f"Act '{act_code}' is not a criminal code supporting conversions. Mappable codes are: {', '.join(sorted(MAPPABLE_ACTS))}."
        }
        
    sec_str = str(section_number).strip()
    if not sec_str:
        return {"error": "Section number is required."}

    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Query section_mappings by lookup_key or section number
        cursor.execute("""
            SELECT * FROM section_mappings
            WHERE source_act = ? AND (source_lookup_key = ? OR source_section = ?)
            ORDER BY id
        """, (src_act, sec_str, sec_str))
        
        mappings = cursor.fetchall()
        
        if not mappings:
            conn.close()
            target_act = CONVERSION_TARGET_MAP.get(src_act, "new/old law")
            return {
                "error": f"Section '{section_number}' not found in conversion table for {src_act} to {target_act}."
            }
            
        results = []
        for m in mappings:
            mapping_dict = dict(m)
            item_status = mapping_dict['status']
            stmt = mapping_dict['mapping_statement']
            
            # Build Source Info
            source_info = {
                "act": mapping_dict['source_act'],
                "section": mapping_dict['source_section'],
                "lookup_key": mapping_dict['source_lookup_key'],
                "title": mapping_dict['source_title'],
                "chapter": mapping_dict['source_chapter']
            }
            
            # Build Target Info
            target_info = None
            if mapping_dict['target_act'] and mapping_dict['target_section']:
                target_info = {
                    "act": mapping_dict['target_act'],
                    "section": mapping_dict['target_section'],
                    "lookup_key": mapping_dict['target_lookup_key'],
                    "title": mapping_dict['target_title'],
                    "chapter": mapping_dict['target_chapter']
                }
            
            # Fetch statutory texts if requested
            if include_text:
                # Source text
                cursor.execute("""
                    SELECT text FROM sections 
                    WHERE act_code = ? AND section_number = ?
                """, (source_info['act'], source_info['section']))
                st = cursor.fetchone()
                source_info['text'] = st['text'] if st else ""
                
                # Target text
                if target_info:
                    cursor.execute("""
                        SELECT text FROM sections 
                        WHERE act_code = ? AND section_number = ?
                    """, (target_info['act'], target_info['section']))
                    tt = cursor.fetchone()
                    target_info['text'] = tt['text'] if tt else ""

            results.append({
                "status": item_status,
                "mapping_statement": stmt,
                "source": source_info,
                "target": target_info
            })
            
        conn.close()
        
        return {
            "source_act": src_act,
            "queried_section": sec_str,
            "total_matches": len(results),
            "conversions": results
        }
    except Exception as e:
        return {"error": str(e)}

# ---------------------------------------------------------
# NEW: CONSTITUTION SCHEDULES & APPENDICES TOOLS
# ---------------------------------------------------------

def get_constitution_schedule(schedule_number: str) -> dict:
    """Get the full text and tables of a specific Schedule of the Constitution of India (2026 Edition).
    Covers all 12 Schedules (First to Twelfth Schedule).

    Examples:
        get_constitution_schedule('Seventh') -> Union, State, and Concurrent Lists
        get_constitution_schedule('7') -> Same as 'Seventh'
        get_constitution_schedule('Eighth') -> Languages
        get_constitution_schedule('First') -> States and Union Territories

    Args:
        schedule_number: Schedule name or number (e.g. 'First', '7', 'Seventh', 'Eighth', '10').
    """
    if not schedule_number:
        return {"error": "schedule_number is required (e.g. 'First', '7', 'Seventh')."}
        
    try:
        clean_s = re.sub(r'schedule', '', str(schedule_number).strip(), flags=re.IGNORECASE).strip()
        clean_s = re.sub(r'(\d+)(st|nd|rd|th)', r'\1', clean_s, flags=re.IGNORECASE).strip().lower()
        norm_word = SCHEDULE_NUM_MAP.get(clean_s, clean_s)
        
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT schedule_number, schedule_title, text
            FROM constitution_schedules
            WHERE LOWER(schedule_number) = ? OR LOWER(schedule_number) = ?
        """, (clean_s, norm_word))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return dict(row)
        return {
            "error": f"Schedule '{schedule_number}' not found. Valid schedules are First through Twelfth (1 to 12)."
        }
    except Exception as e:
        return {"error": str(e)}

def list_constitution_schedules() -> list[dict]:
    """List all 12 Schedules of the Constitution of India with their numbers and titles."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT schedule_number, schedule_title FROM constitution_schedules ORDER BY id")
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        return [{"error": str(e)}]

def get_constitution_appendix(appendix_number: str) -> dict:
    """Get the full text of an Appendix to the Constitution of India (2026 Edition).
    Covers Appendix I (100th Amendment / Land Boundary Agreement),
    Appendix II (J&K Order 2019 / C.O. 272), and Appendix III (Declaration under Article 370(3) / C.O. 273).

    Args:
        appendix_number: 'I', 'II', 'III', or '1', '2', '3'.
    """
    if not appendix_number:
        return {"error": "appendix_number is required (e.g. 'I', 'II', 'III' or '1', '2', '3')."}
        
    try:
        app_map = {'1': 'i', '2': 'ii', '3': 'iii', 'i': 'i', 'ii': 'ii', 'iii': 'iii'}
        clean_a = str(appendix_number).strip().lower().replace("appendix", "").strip()
        norm_num = app_map.get(clean_a, clean_a)
        
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT appendix_number, appendix_title, text
            FROM constitution_appendices
            WHERE LOWER(appendix_number) = ?
        """, (norm_num,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return dict(row)
        return {
            "error": f"Appendix '{appendix_number}' not found. Valid appendices are I, II, III (1 to 3)."
        }
    except Exception as e:
        return {"error": str(e)}

def list_constitution_appendices() -> list[dict]:
    """List all 3 Appendices of the Constitution of India with their numbers and titles."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT appendix_number, appendix_title FROM constitution_appendices ORDER BY id")
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        return [{"error": str(e)}]

def main() -> int:
    acts_count = _get_acts_count()
    parser = argparse.ArgumentParser(
        description=f"Offline Indian statutory lookup over local legal.db ({acts_count} Indian Acts/Rules, SQLite FTS5)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="Full-text BM25 search across Indian Acts")
    p_search.add_argument("query", help="Search keywords (English or Tamil)")
    p_search.add_argument("--act", default=None, help="Optional act code filter (e.g. BNS, IT_ACT, PMLA)")

    p_sec = sub.add_parser("section", help="Fetch exact section text")
    p_sec.add_argument("act", help="Act code (e.g. BNS, BNSS, BSA, IPC, IT_ACT, PMLA)")
    p_sec.add_argument("number", help="Section number (e.g. 318, 63, 66D)")

    p_conv = sub.add_parser("convert", help="Cross-walk IPC<->BNS, CRPC<->BNSS, IEA<->BSA")
    p_conv.add_argument("act", help="Source act code (IPC, BNS, CRPC, BNSS, IEA, BSA)")
    p_conv.add_argument("number", help="Source section number")
    p_conv.add_argument("--no-text", action="store_true", help="Omit full target statutory text")

    p_res = sub.add_parser("resolve", help="Resolve topic or statute name to Act codes")
    p_res.add_argument("query", help="Topic or Act name")

    p_info = sub.add_parser("info", help="Get Act metadata and section count")
    p_info.add_argument("act", help="Act code")

    sub.add_parser("list-acts", help=f"List all {acts_count} Indian Acts/Rules in local legal.db")

    p_ls = sub.add_parser("list-sections", help="List all section numbers and titles in an Act")
    p_ls.add_argument("act", help="Act code")

    p_ch = sub.add_parser("chapter", help="Fetch all sections in a chapter")
    p_ch.add_argument("act", help="Act code")
    p_ch.add_argument("chapter", help="Chapter number or Roman numeral")

    p_rng = sub.add_parser("range", help="Fetch contiguous section range")
    p_rng.add_argument("act", help="Act code")
    p_rng.add_argument("start", help="Start section")
    p_rng.add_argument("end", help="End section")

    args = parser.parse_args()

    if args.cmd == "search":
        result = search_keyword(args.query, args.act)
    elif args.cmd == "section":
        result = get_section(args.act, args.number)
    elif args.cmd == "convert":
        result = convert_section(args.act, args.number, include_text=not args.no_text)
    elif args.cmd == "resolve":
        result = resolve_act(args.query)
    elif args.cmd == "info":
        result = get_act_info(args.act)
    elif args.cmd == "list-acts":
        result = list_acts()
    elif args.cmd == "list-sections":
        result = list_sections(args.act)
    elif args.cmd == "chapter":
        result = get_chapter(args.act, args.chapter)
    elif args.cmd == "range":
        result = get_section_range(args.act, args.start, args.end)
    else:
        parser.error("Unknown command")

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
