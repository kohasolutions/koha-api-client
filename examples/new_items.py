"""Items added in the last days, newest first:  python examples/new_items.py 30"""

import sys
from datetime import date, timedelta

from koha_api import Koha

days = int(sys.argv[1]) if len(sys.argv) > 1 else 30
since = (date.today() - timedelta(days=days)).isoformat()
koha = Koha.from_config()
for item in koha.items.search({"acquisition_date": {">=": since}}, order_by="-acquisition_date", embed="biblio"):
    print(item["acquisition_date"], item["external_id"], item["biblio"]["title"], sep="\t")
