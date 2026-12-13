# TransitIQ heavy-lorry freight pricing

The booking quote and vehicle-availability quote use the same server-side rate card for 12-, 14-, and 16-tyre lorries.

| Route distance | 12 tyre | 14 tyre | 16 tyre |
|---|---:|---:|---:|
| 0–500 km (inclusive) | ₹75/km | ₹90/km | ₹100/km |
| Above 500–1,000 km (inclusive) | ₹70/km | ₹85/km | ₹95/km |
| Above 1,000–1,500 km (inclusive) | ₹67/km | ₹80/km | ₹90/km |
| Above 1,500 km | ₹65/km | ₹76/km | ₹86/km |

Formula: `freight fare = trusted one-way route distance × applicable rate per km`.

Boundary policy: exactly 500 km uses the first slab, exactly 1,000 km uses the second slab, and exactly 1,500 km uses the third slab. The next slab begins immediately above each boundary.

Tolls, loading/unloading, waiting, GST and return-load charges are not included in this automatic estimate. They must be itemized/confirmed separately by operations where applicable. Heavy-lorry category rates replace the generic per-kilometre, weight and passenger add-ons; non-heavy vehicle categories retain the existing generic fare calculation.

The rate card is an initial business configuration supplied/approved in this project conversation, not a guarantee of a market quote. Operations should review route economics and costs before production use.
