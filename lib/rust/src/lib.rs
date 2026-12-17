//! The Rust library shared by the Rust candidates (docs/promise-table.md): it reads a
//! generated dataset (docs/dataset-format.md), builds postal zones and the promise
//! table, keeps stock, and answers the candidate interface's listing query
//! (docs/candidate-interface.md) exactly as the oracle does. A port of lib/go.

pub mod calendar;
pub mod dataset;
pub mod geo;
pub mod listing;
pub mod postal;
pub mod stock;
pub mod table;
pub mod updates;
pub mod zones;

pub type Error = Box<dyn std::error::Error + Send + Sync>;

pub use calendar::{Day, MAX_TIER, parse_now};
pub use dataset::{Dataset, METHOD_NAMES, NUM_METHODS, Rates};
pub use geo::{Drawn, DrawnRow, DrawnTable, Point, Polygon};
pub use listing::{ListingResult, Query, RequestError, error_json, parse_query, parse_search_query};
pub use stock::{Stock, StockEntry};
pub use table::{Choice, Slice, Table};
pub use updates::Event;
pub use zones::{Zones, build_zones};
