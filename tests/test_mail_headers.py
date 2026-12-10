from rv01_roadmap_kpi.bronnen import mail_headers

SHOPS = [
    {"id": "gloeilampgoedkoop", "mailcampaigns": {"account_id": 1932}},
    {"id": "evolar", "mailcampaigns": {"account_id": 2666}},
    {"id": "meerdanlicht", "mailcampaigns": {"account_id": 2663}},
    {"id": "isenvi", "actief": False, "mailcampaigns": {"account_id": 2669}},
    {"id": "zonder"},
]


def test_mail_headers_bearer_en_key_token():
    env = {
        "MAILCAMPAIGNS_GLOEILAMPGOEDKOOP": " Bearer mc1.abc ",
        "MAILCAMPAIGNS_EVOLAR_KEY": "k", "MAILCAMPAIGNS_EVOLAR_TOKEN": "t",
        "MAILCAMPAIGNS_MEERDANLICHT_KEY": "alleen-key",
        "MAILCAMPAIGNS_ISENVI": "mc1.inactief",
    }
    assert mail_headers(SHOPS, env) == [
        {"Authorization": "Bearer mc1.abc"},
        {"x-api-key": "k", "x-api-token": "t"},
    ]
