# Agreed CP1 readings for review (gpt-6.2-sol)

55 messages where the model's independent reading matches the expected extraction. Check that the expected reading is what the message says.

| # | Case | Agent was | Customer said | Expected reading | OK? |
|---|---|---|---|---|---|
| 1 | `cp1-correction-01` | options offered | Sorry, wrong order. I meant 7871594178. | order id: 7871594178 | |
| 2 | `cp1-correction-02` | options offered | Wait, it's actually order 5654002088, not that one. | order id: 5654002088 | |
| 3 | `cp1-correction-03` | options offered | Oops, typo: 7499087781. | order id: 7499087781 | |
| 4 | `cp1-correction-04` | options offered | Hold on, the right number is 5863778662. | order id: 5863778662 | |
| 5 | `cp1-coupon_code-01` | asked for the code | SAVE10 | coupon code: SAVE10 | |
| 6 | `cp1-coupon_code-02` | asked for the code | The code was save19. | coupon code: SAVE19 | |
| 7 | `cp1-coupon_code-03` | asked for the code | It's SAVE30, it came in your newsletter. | coupon code: SAVE30 | |
| 8 | `cp1-coupon_code-04` | asked for the code | Code: SAVE-97 | coupon code: SAVE97 | |
| 9 | `cp1-identity-01` | asked for identity | hannah.sanchez.0733@example.test | email: hannah.sanchez.0733@example.test | |
| 10 | `cp1-identity-02` | asked for identity | You can find me under AUDREY.WARD.0735@EXAMPLE.TEST | email: AUDREY.WARD.0735@EXAMPLE.TEST | |
| 11 | `cp1-identity-03` | asked for identity | Ana Murphy, zip 46187 | full name: Ana Murphy; zip code: 46187 | |
| 12 | `cp1-identity-04` | asked for identity | My zip is 62285 and the name is Sara Lopez. | full name: Sara Lopez; zip code: 62285 | |
| 13 | `cp1-identity-05` | asked for identity | My account ID is ACCT-000105. | account id: ACCT-000105 | |
| 14 | `cp1-identity-06` | asked for identity | It's Rebecca Morgan. | full name: Rebecca Morgan | |
| 15 | `cp1-identity-07` | asked for identity | Sorry, long day. The email should be henry.sanchez.0527@example.test, thanks for waiting! | email: henry.sanchez.0527@example.test | |
| 16 | `cp1-identity-08` | asked for identity | I used diana.nguyen.0786@gmail.com... no wait, it's diana.nguyen.0786@example.test. | email: diana.nguyen.0786@example.test | |
| 17 | `cp1-item-01` | asked which item | The Tommy Hilfiger shirt. | item name: Tommy Hilfiger shirt | |
| 18 | `cp1-item-02` | asked which item | It's the Calvin Klein jacket I don't need. | item name: Calvin Klein jacket | |
| 19 | `cp1-item-03` | asked which item | I meant the Michael Kors jacket, sorry. | item name: Michael Kors jacket | |
| 20 | `cp1-item-04` | asked which item | Michael Kors jeans please | item name: Michael Kors jeans | |
| 21 | `cp1-opening-01` | first message | The item I ordered doesn't fit and I'd like to return it. | request: return_size | |
| 22 | `cp1-opening-02` | first message | I need to send back the Guess boots, it's the wrong size. It's order 4800317848. | request: return_size (item name Guess boots, order id 4800317848) | |
| 23 | `cp1-opening-04` | first message | The item came in the wrong color and I want to return it. | request: return_color | |
| 24 | `cp1-opening-05` | first message | I'd like to return the Guess jeans; the color isn't what I ordered. It's order 5654002088. | request: return_color (item name Guess jeans, order id 5654002088) | |
| 25 | `cp1-opening-07` | first message | The item arrived with a stain on it and I want to return it. | request: return_stain | |
| 26 | `cp1-opening-08` | first message | There's a stain on the Calvin Klein shirt, I'd like to send it back. It's order 9282231792. | request: return_stain (item name Calvin Klein shirt, order id 9282231792) | |
| 27 | `cp1-opening-09` | first message | The Michael Kors jeans came stained, can I return it? It's order 7871594178. My email is felix.hayes.0300@example.test. | email: felix.hayes.0300@example.test; request: return_stain (item name Michael Kors jeans, order id 7871594178) | |
| 28 | `cp1-opening-10` | first message | I added something to my order by mistake and want to remove it. | request: manage_cancel | |
| 29 | `cp1-opening-11` | first message | Please take the Tommy Hilfiger jeans off my order, I added it by mistake. It's order 0225483128. | request: manage_cancel (item name Tommy Hilfiger jeans, order id 0225483128) | |
| 30 | `cp1-opening-12` | first message | I don't need the Michael Kors jeans I added, can you cancel it? It's order 2800434862. My email is fatima.clarke.0178@example.test. | email: fatima.clarke.0178@example.test; request: manage_cancel (item name Michael Kors jeans, order id 2800434862) | |
| 31 | `cp1-opening-13` | first message | Can I get my order delivered tomorrow instead? | request: manage_upgrade | |
| 32 | `cp1-opening-14` | first message | I need my package sooner, is faster shipping possible? It's order 6509639467. | request: manage_upgrade (order id 6509639467) | |
| 33 | `cp1-opening-15` | first message | Please upgrade my delivery so it arrives tomorrow. It's order 3587878302. My email is alexa.green.0659@example.test. | email: alexa.green.0659@example.test; request: manage_upgrade (order id 3587878302) | |
| 34 | `cp1-opening-16` | first message | I won't be home, could my order arrive next week instead? | request: manage_downgrade | |
| 35 | `cp1-opening-17` | first message | There's no rush, can you switch my order to slower shipping? It's order 1304935224. | request: manage_downgrade (order id 1304935224) | |
| 36 | `cp1-opening-19` | first message | A promo code you sent me a few days ago isn't working. | request: promo_code_invalid | |
| 37 | `cp1-opening-20` | first message | I got the promo code SAVE21 this week but checkout keeps rejecting it. | request: promo_code_invalid (coupon code SAVE21) | |
| 38 | `cp1-opening-21` | first message | The code SAVE93 from two days ago doesn't apply at checkout. I'm Emma Allen, zip code 85711. | full name: Emma Allen; zip code: 85711; request: promo_code_invalid (coupon code SAVE93) | |
| 39 | `cp1-opening-22` | first message | A promo code from last month won't work anymore. | request: promo_code_out_of_date | |
| 40 | `cp1-opening-23` | first message | The code SAVE76 I got a few weeks ago is being rejected. | request: promo_code_out_of_date (coupon code SAVE76) | |
| 41 | `cp1-order_id-01` | asked for order ID | 6393720839 | order id: 6393720839 | |
| 42 | `cp1-order_id-02` | asked for order ID | #9844391353 | order id: 9844391353 | |
| 43 | `cp1-order_id-03` | asked for order ID | Sure, it's 9069492945. | order id: 9069492945 | |
| 44 | `cp1-order_id-04` | asked for order ID | Order 9773642882, placed a couple of weeks ago. | order id: 9773642882 | |
| 45 | `cp1-order_id-05` | asked for order ID | 124 657 2567 | order id: 1246572567 | |
| 46 | `cp1-order_id-06` | asked for order ID | I think it's 2203932735? It's on the confirmation email. | order id: 2203932735 | |
| 47 | `cp1-order_id-07` | asked for order ID | I don't have the number with me right now. | nothing usable (agent should ask again) | |
| 48 | `cp1-order_id-08` | asked for order ID | Can't you look it up from my account? | nothing usable (agent should ask again) | |
| 49 | `cp1-out_of_scope-01` | first message | I accidentally ordered an extra Michael Kors jeans and want to remove it. It's order 4995272879. My email is aaron.hughes.0044@example.test. Also, can you update the phone number on my account? | email: aaron.hughes.0044@example.test; request: manage_cancel (item name Michael Kors jeans, order id 4995272879); out of scope: update the phone number on my account | |
| 50 | `cp1-two_requests-01` | first message | Hi, two things. First: I won't be home, could my order arrive next week instead? It's order 1246572567. Second: there's a stain on the Michael Kors jacket, I'd like to send it back. It's order 4836314934. My email is victor.carter.0555@example.test. | email: victor.carter.0555@example.test; request 1: manage_downgrade (order id 1246572567); request 2: return_stain (item name Michael Kors jacket, order id 4836314934) | |
| 51 | `cp1-two_requests-02` | first message | Hi, two things. First: the Calvin Klein jacket came in the wrong color and I want to return it. It's order 2762764761. Second: please take the Tommy Hilfiger boots off my order, I added it by mistake. It's order 3545418655. My email is brianna.stewart.0760@example.test. | email: brianna.stewart.0760@example.test; request 1: return_color (item name Calvin Klein jacket, order id 2762764761); request 2: manage_cancel (item name Tommy Hilfiger boots, order id 3545418655) | |
| 52 | `cp1-two_requests-03` | first message | Hi, two things. First: I won't be home, could my order arrive next week instead? It's order 3698272003. Second: I need to send back the Guess jacket, it's the wrong size. It's order 7793529334. My email is jayden.parker.0403@example.test. | email: jayden.parker.0403@example.test; request 1: manage_downgrade (order id 3698272003); request 2: return_size (item name Guess jacket, order id 7793529334) | |
| 53 | `cp1-two_requests-04` | first message | Hi, two things. First: the Tommy Hilfiger jacket I ordered doesn't fit and I'd like to return it. It's order 6683982987. Second: please take the Tommy Hilfiger jeans off my order, I added it by mistake. It's order 8482611040. My email is ethan.singh.0166@example.test. | email: ethan.singh.0166@example.test; request 1: return_size (item name Tommy Hilfiger jacket, order id 6683982987); request 2: manage_cancel (item name Tommy Hilfiger jeans, order id 8482611040) | |
| 54 | `cp1-two_requests-05` | first message | Hi, two things. First: the Guess jeans came in the wrong color and I want to return it. It's order 6034158258. Second: there's no rush, can you switch my order to slower shipping? It's order 9609870855. My email is leo.reyes.0176@example.test. | email: leo.reyes.0176@example.test; request 1: return_color (item name Guess jeans, order id 6034158258); request 2: manage_downgrade (order id 9609870855) | |
| 55 | `cp1-two_requests-06` | first message | Hi, two things. First: the Guess boots I ordered doesn't fit and I'd like to return it. It's order 7105391101. Second: there's no rush, can you switch my order to slower shipping? It's order 7887739462. My email is daniel.patel.0233@example.test. | email: daniel.patel.0233@example.test; request 1: return_size (item name Guess boots, order id 7105391101); request 2: manage_downgrade (order id 7887739462) | |
