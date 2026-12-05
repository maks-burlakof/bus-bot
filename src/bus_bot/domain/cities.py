from bus_bot.domain.models import City

CITIES: tuple[City, ...] = (
    City(name="Шумилино", external_id="c621986"),
    City(name="Витебск", external_id="c620127"),
    City(name="Минск", external_id="c625144"),
    City(name="Лепель", external_id="c625743"),
)

CITY_BY_NAME: dict[str, City] = {city.name.casefold(): city for city in CITIES}
CITY_BY_ID: dict[str, City] = {city.external_id: city for city in CITIES}


def find_city(name: str) -> City | None:
    return CITY_BY_NAME.get(name.casefold())


def get_city(city_id: str) -> City:
    return CITY_BY_ID[city_id]
