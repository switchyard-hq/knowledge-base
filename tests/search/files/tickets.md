# Known problems

## PAY-1187

Refunds over 10,000 were rounded down to a whole number. Fixed in release 8.4.2.

## PAY-1188

The invoice list loads slowly for customers with more than a thousand invoices. Planned for the spring.

## PAY-1191

Payments in Japanese yen showed two decimals. Fixed in release 8.4.3.

## WEB-0342

The search box lost focus on Safari 18. Work around it by pressing the slash key.

## WEB-0351

Dark mode left the calendar unreadable. Fixed in release 8.5.0.

## OPS-0077

Nightly backups stopped after the disk filled up. The disk is now watched and old backups go after 30 days.
