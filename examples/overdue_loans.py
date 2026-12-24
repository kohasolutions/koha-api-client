"""Overdue loans with the title and the patron, as CSV:  python examples/overdue_loans.py > overdue.csv"""

import csv
import sys
from datetime import datetime, timezone

from koha_api import Koha

koha = Koha.from_config()
now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
writer = csv.writer(sys.stdout)
writer.writerow(["due", "cardnumber", "surname", "barcode", "title"])
for loan in koha.checkouts.search({"due_date": {"<": now}}, order_by="+due_date", embed="patron,item.biblio"):
    patron, item = loan["patron"], loan["item"]
    title = item["biblio"]["title"]
    writer.writerow([loan["due_date"][:10], patron["cardnumber"], patron["surname"], item["external_id"], title])
