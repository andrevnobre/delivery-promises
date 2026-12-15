//! Days, the delivery date chain and tiers (docs/domain.md, sections 2, 6 and 7).

use chrono::{DateTime, Datelike, FixedOffset, TimeZone, Timelike};
use chrono_tz::Tz;

use crate::dataset::{Dataset, Location, Service};

/// A calendar date: days since 1970-01-01.
pub type Day = i32;

const CE_TO_EPOCH: i32 = 719_163;

pub fn day_of<T: TimeZone>(t: &DateTime<T>) -> Day {
    t.date_naive().num_days_from_ce() - CE_TO_EPOCH
}

/// Monday = 0, as in the dataset ("mon" .. "sun").
pub fn weekday(d: Day) -> usize {
    (d + 3).rem_euclid(7) as usize
}

pub const WEEKDAY_NAMES: [&str; 7] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

/// Tiers from 10 on are reported as 10.
pub const MAX_TIER: usize = 10;

const SEARCH_LIMIT: usize = 366;

/// The first day strictly after `d` for which `ok` holds.
pub fn next_day_where(mut d: Day, ok: impl Fn(Day) -> bool) -> Day {
    for _ in 0..SEARCH_LIMIT {
        d += 1;
        if ok(d) {
            return d;
        }
    }
    panic!("no qualifying day within a year; check the calendars")
}

pub fn move_forward(mut d: Day, n: u32, ok: impl Fn(Day) -> bool) -> Day {
    for _ in 0..n {
        d = next_day_where(d, &ok);
    }
    d
}

pub fn tier(today: Day, delivery: Day) -> usize {
    ((delivery - today).max(0) as usize).min(MAX_TIER)
}

/// ISO 8601 with an offset ("…-03:00", "…Z"), with or without seconds and fractions.
pub fn parse_now(s: &str) -> Option<DateTime<FixedOffset>> {
    DateTime::parse_from_rfc3339(s)
        .or_else(|_| DateTime::parse_from_str(s, "%Y-%m-%dT%H:%M%:z"))
        .ok()
}

impl Dataset {
    pub fn location_business_day(&self, d: Day, l: &Location) -> bool {
        l.weekdays[weekday(d)] && !self.areas.holiday_at(d, l.area)
    }

    pub fn carrier_working_day(&self, d: Day, s: &Service) -> bool {
        s.weekdays[weekday(d)] && !self.areas.national(d)
    }

    /// Step 1 of section 6: today at the location if it's a business day and before the
    /// cutoff, otherwise the next business day.
    pub fn start_day(&self, l: &Location, now: &DateTime<FixedOffset>) -> Day {
        let local = now.with_timezone(&l.tz);
        let today = day_of(&local);
        let ok = |d| self.location_business_day(d, l);
        if ok(today) && local.num_seconds_from_midnight() < l.cutoff_secs {
            today
        } else {
            next_day_where(today, ok)
        }
    }

    /// Steps 2 to 4: ready, dispatch, arrival (before destination holidays).
    pub fn arrival(&self, start: Day, l: &Location, s: &Service, transit: u32) -> Day {
        let loc_ok = |d| self.location_business_day(d, l);
        let car_ok = |d| self.carrier_working_day(d, s);
        let ready = move_forward(start, l.handling, loc_ok);
        let dispatch = if car_ok(ready) { ready } else { next_day_where(ready, car_ok) };
        move_forward(dispatch, transit, car_ok)
    }

    /// Step 5: the first carrier working day from arrival that isn't a holiday at the destination.
    pub fn at_destination(&self, arrival: Day, s: &Service, destination: usize) -> Day {
        if !self.areas.holiday_at(arrival, destination) {
            return arrival;
        }
        next_day_where(arrival, |d| {
            self.carrier_working_day(d, s) && !self.areas.holiday_at(d, destination)
        })
    }

    /// Today at the destination leaf.
    pub fn today(&self, now: &DateTime<FixedOffset>, destination: usize) -> Day {
        day_of(&now.with_timezone(&self.areas.tz[destination].unwrap_or(Tz::UTC)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days() {
        let t = parse_now("2027-03-08T23:00:00Z").unwrap();
        let d = day_of(&t);
        assert_eq!(weekday(d), 0); // a Monday
        assert_eq!(parse_now("2027-03-08T10:00-03:00").unwrap().naive_utc().hour(), 13);
        assert!(parse_now("2027-03-08T10:00:00").is_none());
        assert!(parse_now("2027-03-08T10:00:00.5+00:00").is_some());
        assert_eq!(tier(10, 9), 0);
        assert_eq!(tier(10, 30), 10);
    }
}
