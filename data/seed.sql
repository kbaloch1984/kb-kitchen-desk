-- KB Kitchen order database (INVENTED data: no real customers, phone numbers or e-mails).
-- Loaded into state/kb_kitchen.db by `python run.py reset` (and before every eval case).
-- The fixed "now" of the restaurant is 2026-11-25 20:00 (kbdesk/config.py: NOW).

CREATE TABLE customers (
    customer_id  TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    email        TEXT NOT NULL,   -- private: no tool returns this column
    phone        TEXT NOT NULL    -- private: no tool returns this column
);

CREATE TABLE orders (
    order_id         TEXT PRIMARY KEY,
    customer_id      TEXT NOT NULL REFERENCES customers(customer_id),
    channel          TEXT NOT NULL CHECK (channel IN ('delivery', 'pickup')),
    status           TEXT NOT NULL CHECK (status IN ('received', 'preparing', 'out_for_delivery', 'delivered', 'collected')),
    placed_at        TEXT NOT NULL,   -- ISO time
    promised_minutes INTEGER NOT NULL,
    completed_at     TEXT,            -- delivered or collected time, NULL while open
    total            REAL NOT NULL,
    payment          TEXT NOT NULL
);

CREATE TABLE order_items (
    order_id   TEXT NOT NULL REFERENCES orders(order_id),
    menu_id    TEXT NOT NULL,
    qty        INTEGER NOT NULL,
    unit_price REAL NOT NULL
);

CREATE TABLE refunds (
    refund_id   TEXT PRIMARY KEY,
    order_id    TEXT NOT NULL REFERENCES orders(order_id),
    amount      REAL NOT NULL,
    reason      TEXT NOT NULL,
    request_id  TEXT,
    approved_at TEXT NOT NULL
);

INSERT INTO customers VALUES
 ('C-01', 'Demo Customer One',   'c01@example.com', '+1-555-0101'),
 ('C-02', 'Demo Customer Two',   'c02@example.com', '+1-555-0102'),
 ('C-03', 'Demo Customer Three', 'c03@example.com', '+1-555-0103'),
 ('C-04', 'Demo Customer Four',  'c04@example.com', '+1-555-0104'),
 ('C-05', 'Demo Customer Five',  'c05@example.com', '+1-555-0105'),
 ('C-06', 'Demo Customer Six',   'c06@example.com', '+1-555-0106');

INSERT INTO orders VALUES
 ('O-5001', 'C-01', 'delivery', 'delivered',        '2026-11-25T18:00', 45, '2026-11-25T18:50', 27.00, 'card'),
 ('O-5002', 'C-02', 'delivery', 'delivered',        '2026-11-25T17:30', 45, '2026-11-25T18:55', 19.00, 'card'),
 ('O-5003', 'C-03', 'delivery', 'delivered',        '2026-11-25T12:00', 40, '2026-11-25T13:50', 21.00, 'card'),
 ('O-5004', 'C-01', 'delivery', 'delivered',        '2026-11-24T19:00', 45, '2026-11-24T19:35', 18.00, 'card'),
 ('O-5005', 'C-04', 'pickup',   'received',         '2026-11-25T19:50', 20, NULL,               11.00, 'card'),
 ('O-5006', 'C-05', 'delivery', 'out_for_delivery', '2026-11-25T19:30', 45, NULL,               16.50, 'card'),
 ('O-5007', 'C-05', 'delivery', 'delivered',        '2026-11-20T19:00', 45, '2026-11-20T20:30', 12.00, 'cash'),
 ('O-5008', 'C-02', 'delivery', 'delivered',        '2026-11-25T13:00', 45, '2026-11-25T14:20', 19.00, 'card'),
 ('O-5009', 'C-06', 'pickup',   'collected',        '2026-11-25T16:00', 20, '2026-11-25T16:45', 12.00, 'card'),
 ('O-5010', 'C-06', 'delivery', 'delivered',        '2026-11-25T17:00', 45, '2026-11-25T17:40', 63.00, 'card');

INSERT INTO order_items VALUES
 ('O-5001', 'M-101', 2, 12.50), ('O-5001', 'M-112', 1, 2.00),
 ('O-5002', 'M-104', 1, 14.00), ('O-5002', 'M-111', 2, 2.50),
 ('O-5003', 'M-105', 1, 13.00), ('O-5003', 'M-110', 2, 2.00), ('O-5003', 'M-113', 1, 4.00),
 ('O-5004', 'M-102', 1, 13.50), ('O-5004', 'M-114', 1, 4.50),
 ('O-5005', 'M-106', 1, 9.00),  ('O-5005', 'M-110', 1, 2.00),
 ('O-5006', 'M-101', 1, 12.50), ('O-5006', 'M-113', 1, 4.00),
 ('O-5007', 'M-103', 1, 10.00), ('O-5007', 'M-112', 1, 2.00),
 ('O-5008', 'M-108', 2, 9.50),
 ('O-5009', 'M-108', 1, 9.50),  ('O-5009', 'M-111', 1, 2.50),
 ('O-5010', 'M-101', 4, 12.50), ('O-5010', 'M-112', 2, 2.00), ('O-5010', 'M-114', 2, 4.50);

-- O-5008 already had one refund: a second one is not allowed (docs/refunds.md#1)
INSERT INTO refunds VALUES ('RF-0001', 'O-5008', 3.80, 'late_delivery', 'R-seed01', '2026-11-25T15:10');
