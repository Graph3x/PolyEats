CREATE ROLE address LOGIN PASSWORD 'address';
CREATE DATABASE address OWNER address;
REVOKE CONNECT ON DATABASE address FROM PUBLIC;

CREATE ROLE "user" LOGIN PASSWORD 'user';
CREATE DATABASE "user" OWNER "user";
REVOKE CONNECT ON DATABASE "user" FROM PUBLIC;

CREATE ROLE restaurant LOGIN PASSWORD 'restaurant';
CREATE DATABASE restaurant OWNER restaurant;
REVOKE CONNECT ON DATABASE restaurant FROM PUBLIC;

CREATE ROLE account LOGIN PASSWORD 'account';
CREATE DATABASE account OWNER account;
REVOKE CONNECT ON DATABASE account FROM PUBLIC;

CREATE ROLE "courier-profile" LOGIN PASSWORD 'courier-profile';
CREATE DATABASE "courier-profile" OWNER "courier-profile";
REVOKE CONNECT ON DATABASE "courier-profile" FROM PUBLIC;

CREATE ROLE review LOGIN PASSWORD 'review';
CREATE DATABASE review OWNER review;
REVOKE CONNECT ON DATABASE review FROM PUBLIC;

CREATE ROLE promotion LOGIN PASSWORD 'promotion';
CREATE DATABASE promotion OWNER promotion;
REVOKE CONNECT ON DATABASE promotion FROM PUBLIC;

CREATE ROLE "order-state" LOGIN PASSWORD 'order-state';
CREATE DATABASE "order-state" OWNER "order-state";
REVOKE CONNECT ON DATABASE "order-state" FROM PUBLIC;

CREATE ROLE "order" LOGIN PASSWORD 'order';
CREATE DATABASE "order" OWNER "order";
REVOKE CONNECT ON DATABASE "order" FROM PUBLIC;

CREATE ROLE payment LOGIN PASSWORD 'payment';
CREATE DATABASE payment OWNER payment;
REVOKE CONNECT ON DATABASE payment FROM PUBLIC;

CREATE ROLE dispatch LOGIN PASSWORD 'dispatch';
CREATE DATABASE dispatch OWNER dispatch;
REVOKE CONNECT ON DATABASE dispatch FROM PUBLIC;

CREATE ROLE capacity LOGIN PASSWORD 'capacity';
CREATE DATABASE capacity OWNER capacity;
REVOKE CONNECT ON DATABASE capacity FROM PUBLIC;

\c address
SET ROLE address;
\i /schemas/address.sql

\c user
SET ROLE "user";
\i /schemas/user.sql

\c restaurant
SET ROLE restaurant;
\i /schemas/restaurant.sql

\c account
SET ROLE account;
\i /schemas/account.sql

\c courier-profile
SET ROLE "courier-profile";
\i /schemas/courier-profile.sql

\c review
SET ROLE review;
\i /schemas/review.sql

\c promotion
SET ROLE promotion;
\i /schemas/promotion.sql

\c order-state
SET ROLE "order-state";
\i /schemas/order-state.sql

\c order
SET ROLE "order";
\i /schemas/order.sql

\c payment
SET ROLE payment;
\i /schemas/payment.sql

\c dispatch
SET ROLE dispatch;
\i /schemas/dispatch.sql

\c capacity
SET ROLE capacity;
\i /schemas/capacity.sql
