"""A ticket of several flights, each with its own route and date (2026-12-21).

`TicketDetails.flights` (and a package flight's details) keeps them as
[{'route': 'LOS-DXB', 'date': '2027-01-10'}, ...] in travel order, and is null
for a one way or return ticket. The ticket's own route and dates are worked
out from them, so everything that reads those keeps working.
"""

from datetime import date

MIN_FLIGHTS = 2
MAX_FLIGHTS = 10


def joined_route(flights):
    """One route for the ticket: flights that connect are joined (LOS-DXB and
    DXB-LHR give LOS-DXB-LHR), a gap starts again after a comma."""
    parts = []
    for flight in flights:
        stops = flight['route'].split('-')
        if parts and parts[-1][-1] == stops[0]:
            parts[-1] += stops[1:]
        else:
            parts.append(stops)
    return ', '.join('-'.join(part) for part in parts)


def return_day(flights):
    """The last flight's date when it lands where the first one left, else None."""
    first, last = flights[0], flights[-1]
    return last['date'] if last['route'].split('-')[-1] == first['route'].split('-')[0] else None


def flight_lines(flights):
    """Each flight as text: "LOS-DXB, 10 Jan 2027"."""
    return [f"{flight['route']}, {date.fromisoformat(flight['date']):%d %b %Y}" for flight in flights or []]


def flights_text(flights):
    return '; '.join(flight_lines(flights))
