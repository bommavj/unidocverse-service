# Form-reading benchmark

6 documents · official IRS layouts · fictional values

| Variant | Boxes read exactly | Type correct |
|---|---|---|
| clean | 12/12 (100%) | 0/2 |
| scan | 5/12 (42%) | 0/2 |
| photo | 9/12 (75%) | 0/2 |
| **all** | **26/36 (72%)** | 0/6 |

| Form | Boxes read exactly | Type correct |
|---|---|---|
| f1099nec | 10/18 (56%) | 0/3 |
| fw2 | 16/18 (89%) | 0/3 |

## Misses

- **fw2_clean.pdf** · type None: 
- **fw2_scan.pdf** · type None: 5 want 381.94 got [516.24]; 6 want 552.28 got [381.94]
- **fw2_photo.pdf** · type None: 
- **f1099nec_clean.pdf** · type None: 
- **f1099nec_scan.pdf** · type None: 4 want 155,912.23 got [16776.49]; 1c want 144,373.54 got —; 3 want 16,776.49 got —; 1b want 23,593.15 got —; 1d want 14,001.58 got [23593.15, 144373.54]
- **f1099nec_photo.pdf** · type None: 4 want 155,912.23 got [16776.49]; 3 want 16,776.49 got —; 1d want 14,001.58 got —
