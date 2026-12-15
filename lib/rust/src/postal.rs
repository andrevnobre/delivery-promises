//! Brazilian postal codes as integer keys, and lookups over sorted intervals.

#[derive(Debug, PartialEq, Eq)]
pub enum PostalError {
    Invalid,
    Unknown,
}

/// Normalize a CEP ("01310-100", "01.310-100", "01310100") and read its 8 digits as an integer.
pub fn brazil_key(raw: &str) -> Result<i64, PostalError> {
    let mut key = 0i64;
    let mut n = 0;
    for c in raw.chars() {
        if c == '.' || c == '-' || c.is_whitespace() {
            continue;
        }
        let d = c.to_digit(10).filter(|_| c.is_ascii_digit()).ok_or(PostalError::Invalid)?;
        key = key * 10 + d as i64;
        n += 1;
        if n > 8 {
            return Err(PostalError::Invalid);
        }
    }
    if n != 8 {
        return Err(PostalError::Invalid);
    }
    Ok(key)
}

/// Sorted, disjoint closed key intervals, each with a value.
#[derive(Default, Debug, Clone)]
pub struct Intervals {
    pub start: Vec<i64>,
    pub end: Vec<i64>,
    pub value: Vec<u32>,
}

impl Intervals {
    pub fn find(&self, key: i64) -> Option<u32> {
        let i = self.start.partition_point(|&s| s <= key);
        (i > 0 && key <= self.end[i - 1]).then(|| self.value[i - 1])
    }

    pub fn len(&self) -> usize {
        self.start.len()
    }

    pub fn is_empty(&self) -> bool {
        self.start.is_empty()
    }

    pub fn push(&mut self, start: i64, end: i64, value: u32) {
        self.start.push(start);
        self.end.push(end);
        self.value.push(value);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys() {
        for raw in ["01310-100", "01.310-100", "01310100", " 01310 100"] {
            assert_eq!(brazil_key(raw), Ok(1_310_100), "{raw}");
        }
        for raw in ["0131010", "013101000", "01310-10a", "", "0131010٣"] {
            assert_eq!(brazil_key(raw), Err(PostalError::Invalid), "{raw}");
        }
    }

    #[test]
    fn intervals() {
        let mut iv = Intervals::default();
        iv.push(10, 19, 1);
        iv.push(30, 30, 2);
        assert_eq!(iv.find(9), None);
        assert_eq!(iv.find(10), Some(1));
        assert_eq!(iv.find(19), Some(1));
        assert_eq!(iv.find(20), None);
        assert_eq!(iv.find(30), Some(2));
        assert_eq!(iv.find(31), None);
    }
}
