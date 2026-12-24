"""Call the Koha library system's REST API, with the sign-in handled for you.

from koha_api import Koha, contains

koha = Koha.from_config()                      # what `koha-api login` saved
for patron in koha.patrons.search(surname=contains("khan")):
    print(patron["cardnumber"], patron["surname"])
"""

from .client import Collection, Koha, Response, contains
from .config import Profile
from .errors import KohaError

__version__ = "1.0.0"
__all__ = ["Collection", "Koha", "KohaError", "Profile", "Response", "__version__", "contains"]
