/*
 * A ticket's flights: one way (route, one date), return (route, two dates) or
 * multiple flights, each with its own route and date. The API works out the
 * ticket's own route and dates from several flights (api/service_requests/flights.py).
 */

export type Flight = { route: string; date: string };
export type Trip = "one_way" | "return" | "multiple";

export const TRIPS: Array<{ value: Trip; label: string }> = [
  { value: "one_way", label: "One way" },
  { value: "return", label: "Return" },
  { value: "multiple", label: "Multiple flights" },
];
export const MIN_FLIGHTS = 2;
export const MAX_FLIGHTS = 10;
const MAX_ROUTE = 100;
const ROUTE = /^[A-Z]{3}(-[A-Z]{3})+$/;

/** The part of a ticket (or a package's flight) this is about. */
export type TripValues = {
  trip: Trip;
  departure_date: string;
  return_date: string;
  route: string;
  /** Used for multiple flights only. */
  flights: Flight[];
};

export const EMPTY_TRIP: TripValues = {
  trip: "one_way",
  departure_date: "",
  return_date: "",
  route: "",
  flights: [],
};

export const cleanRoute = (route: string) => route.replace(/\s/g, "").toUpperCase();

/** One route for the ticket: flights that connect are joined, a gap starts again after a comma. */
export function joinedRoute(flights: Flight[]): string {
  const parts: string[][] = [];
  for (const flight of flights) {
    const stops = cleanRoute(flight.route).split("-").filter(Boolean);
    if (!stops.length) continue;
    const last = parts.at(-1);
    if (last && last.at(-1) === stops[0]) last.push(...stops.slice(1));
    else parts.push(stops);
  }
  return parts.map((part) => part.join("-")).join(", ");
}

/** The whole route, whatever the trip type. */
export const routeOf = (trip: TripValues) => (trip.trip === "multiple" ? joinedRoute(trip.flights) : cleanRoute(trip.route));

/** The trip type of a saved ticket, with its flights. */
export function savedTrip(flights: Flight[] | null | undefined, returnDate: string | null | undefined): Pick<TripValues, "trip" | "flights"> {
  if (flights?.length) return { trip: "multiple", flights: flights.map((flight) => ({ ...flight })) };
  return { trip: returnDate ? "return" : "one_way", flights: [] };
}

/** What changes with the trip type: the first flights are filled in from what was already typed. */
export function changeTrip(current: TripValues, trip: Trip): Partial<TripValues> {
  if (trip !== "multiple" || current.flights.length) return { trip };
  return {
    trip,
    flights: [
      { route: current.route, date: current.departure_date },
      { route: "", date: current.trip === "return" ? current.return_date : "" },
    ],
  };
}

/** What the API takes: several flights, or a route with its dates. */
export function tripPayload(trip: TripValues) {
  if (trip.trip === "multiple") {
    return { flights: trip.flights.map((flight) => ({ route: cleanRoute(flight.route), date: flight.date })) };
  }
  return {
    departure_date: trip.departure_date,
    return_date: trip.trip === "return" ? trip.return_date : null,
    route: cleanRoute(trip.route),
  };
}

/** The API's rules, before sending. Problems of a flight are on `flights.<n>.<field>`. */
export function checkTrip(trip: TripValues, put: (field: string, message: string) => void) {
  const checkRoute = (field: string, value: string) => {
    const route = cleanRoute(value);
    if (!route) put(field, "Route is required.");
    else if (!ROUTE.test(route)) put(field, "Route must be airport codes separated by hyphens, e.g. LOS-ABV.");
  };
  if (trip.trip !== "multiple") {
    if (!trip.departure_date) put("departure_date", "Departure date is required.");
    if (trip.trip === "return") {
      if (!trip.return_date) put("return_date", "Return date is required.");
      else if (trip.departure_date && trip.return_date < trip.departure_date) {
        put("return_date", "Return date cannot be before the departure date.");
      }
    }
    checkRoute("route", trip.route);
    return;
  }
  trip.flights.forEach((flight, index) => {
    checkRoute(`flights.${index}.route`, flight.route);
    const before = trip.flights[index - 1]?.date;
    if (!flight.date) put(`flights.${index}.date`, "Date is required.");
    else if (before && flight.date < before) put(`flights.${index}.date`, `This date is before flight ${index}.`);
  });
  if (joinedRoute(trip.flights).length > MAX_ROUTE) {
    put("flights", "These routes are too long together. Leave out some of the stops.");
  }
}

/** The trip in words, for the form's review and a package's flight: [label, value] rows. */
export function tripRows(trip: TripValues, day: (date: string) => string): Array<[string, string]> {
  if (trip.trip === "multiple") {
    return [["Flights", trip.flights.map((flight) => `${cleanRoute(flight.route)}, ${flight.date ? day(flight.date) : ""}`).join("\n")]];
  }
  const dates = trip.trip === "return" ? [trip.departure_date, trip.return_date] : [trip.departure_date];
  return [
    ["Travel", dates.filter(Boolean).map(day).join(" to ")],
    ["Route", cleanRoute(trip.route)],
  ];
}
