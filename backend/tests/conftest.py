import os

# The local OTP fixture must be explicitly enabled by test configuration.
os.environ["APP_ENV"]="test"
os.environ["OTP_TEST_MODE"]="true"
