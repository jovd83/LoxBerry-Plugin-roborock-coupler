#!/usr/bin/perl
use strict;
use warnings;

use CGI;
use HTML::Template;
use JSON::PP ();
use LoxBerry::System;
use LoxBerry::Web;

my $cgi = CGI->new;
my $version = "1.1.2";
my $defaultsfile = "$lbpconfigdir/default.json";
my $persistdir = "$lbhomedir/data/system/roborock-coupler";
my $userfile = "$persistdir/user.json";
my $legacy_userfile = "$lbpconfigdir/user.json";
my $statusfile = "$lbpdatadir/status.json";
my $saved = 0;
my $code_requested = 0;
my $errormsg = "";
my $authmsg = "";

sub read_json_file {
    my ($file) = @_;
    return {} if !-f $file;
    open my $fh, "<:encoding(UTF-8)", $file or return {};
    local $/;
    my $raw = <$fh>;
    close $fh;
    my $data = eval { JSON::PP->new->decode($raw) };
    return ref($data) eq "HASH" ? $data : {};
}

sub merge_hash {
    my ($base, $override) = @_;
    my %merged = %{$base || {}};
    for my $key (keys %{$override || {}}) {
        if (ref($merged{$key}) eq "HASH" && ref($override->{$key}) eq "HASH") {
            $merged{$key} = merge_hash($merged{$key}, $override->{$key});
        } else {
            $merged{$key} = $override->{$key};
        }
    }
    return \%merged;
}

sub rc_trim {
    my ($value) = @_;
    $value = "" if !defined $value;
    $value =~ s/^\s+|\s+$//g;
    return $value;
}

sub clamp_int {
    my ($value, $default, $min, $max) = @_;
    $value = $default if !defined($value) || $value !~ /^\d+$/;
    $value = int($value);
    $value = $min if $value < $min;
    $value = $max if $value > $max;
    return $value;
}

sub sanitize_topic_prefix {
    my ($value) = @_;
    $value = rc_trim($value || "roborock-coupler");
    $value =~ s{/}{}g;
    $value =~ s/[^A-Za-z0-9_.-]+/_/g;
    $value =~ s/^_+|_+$//g;
    return $value || "roborock-coupler";
}

sub sanitize_topic_segment {
    my ($value, $fallback) = @_;
    $fallback ||= "device";
    $value = rc_trim($value || "");
    $value =~ s{/}{}g;
    $value =~ s/[^A-Za-z0-9_.-]+/_/g;
    $value =~ s/^_+|_+$//g;
    $value = lc($value);
    return $value || $fallback;
}

sub boolish {
    my ($value, $default) = @_;
    return $default if !defined $value;
    return $value ? 1 : 0 if ref(\$value) eq "SCALAR" && $value =~ /^(?:0|1)$/;
    my $text = lc(rc_trim($value));
    return 0 if $text eq "" || $text eq "0" || $text eq "false" || $text eq "no" || $text eq "off";
    return 1;
}

sub normalize_device {
    my ($device, $index) = @_;
    return undef if ref($device) ne "HASH";
    my $source_id = rc_trim($device->{source_id} || "");
    my $default_topic_id = sanitize_topic_segment(
        $device->{default_topic_id} || $source_id || $device->{id} || $device->{name},
        "vacuum_" . ($index + 1)
    );
    my $id = sanitize_topic_segment($device->{id} || $default_topic_id, $default_topic_id);
    my $name = rc_trim($device->{name} || $id);
    my $group = rc_trim($device->{group} || "all");
    my $model = rc_trim($device->{model} || "");
    my $enabled = exists $device->{enabled} ? boolish($device->{enabled}, 1) : 1;
    my %row = (
        id => $id,
        name => $name,
        group => $group,
        enabled => $enabled ? JSON::PP::true : JSON::PP::false,
        default_topic_id => $default_topic_id,
    );
    $row{source_id} = $source_id if $source_id ne "";
    $row{model} = $model if $model ne "";
    $row{discovered} = $device->{discovered} ? JSON::PP::true : JSON::PP::false if exists $device->{discovered};
    return \%row;
}

sub parse_device_table {
    my ($cgi, $cfg) = @_;
    my $count = scalar $cgi->param("device_count");
    $count = 0 if !defined($count) || $count !~ /^\d+$/;
    $count = 100 if $count > 100;
    my @devices;
    for my $i (0 .. ($count - 1)) {
        my %device = (
            source_id => rc_trim(scalar $cgi->param("device_source_id_$i") || ""),
            default_topic_id => rc_trim(scalar $cgi->param("device_default_topic_id_$i") || ""),
            id => scalar $cgi->param("device_id_$i"),
            name => scalar $cgi->param("device_name_$i"),
            group => scalar $cgi->param("device_group_$i"),
            model => scalar $cgi->param("device_model_$i"),
            enabled => $cgi->param("device_enabled_$i") ? JSON::PP::true : JSON::PP::false,
            discovered => $cgi->param("device_source_id_$i") ? JSON::PP::true : JSON::PP::false,
        );
        my $normalized = normalize_device(\%device, $i);
        push @devices, $normalized if $normalized;
    }
    if (!@devices && ref($cfg->{devices}) eq "ARRAY") {
        for my $i (0 .. $#{$cfg->{devices}}) {
            my $normalized = normalize_device($cfg->{devices}->[$i], $i);
            push @devices, $normalized if $normalized;
        }
    }
    push @devices, { id => "main", name => "Main vacuum", group => "all", enabled => JSON::PP::true, default_topic_id => "main" } if !@devices;
    return \@devices;
}

sub device_rows {
    my ($cfg) = @_;
    my @rows;
    my $devices = ref($cfg->{devices}) eq "ARRAY" ? $cfg->{devices} : [];
    for my $i (0 .. $#{$devices}) {
        my $device = normalize_device($devices->[$i], $i);
        next if !$device;
        my $label = $device->{name} || $device->{id};
        $label .= " (" . $device->{model} . ")" if $device->{model};
        push @rows, {
            INDEX => scalar(@rows),
            SOURCE_ID => $device->{source_id} || "",
            DEFAULT_TOPIC_ID => $device->{default_topic_id} || $device->{id} || "",
            TOPIC_ID => $device->{id} || "",
            NAME => $device->{name} || "",
            GROUP => $device->{group} || "all",
            MODEL => $device->{model} || "",
            ENABLED => boolish($device->{enabled}, 1),
            DISCOVERED => $device->{source_id} ? 1 : 0,
            ROW_LABEL => $label,
        };
    }
    return \@rows;
}

sub write_user_file {
    my ($data) = @_;
    mkdir $persistdir if !-d $persistdir;
    my $json = JSON::PP->new->utf8->pretty->canonical->encode($data);
    my $tmpfile = "$userfile.tmp";
    open my $fh, ">:encoding(UTF-8)", $tmpfile or return "Could not write to $tmpfile: $!";
    print {$fh} $json;
    close $fh;
    chmod 0600, $tmpfile;
    rename($tmpfile, $userfile) or return "Could not replace $userfile: $!";
    return "";
}

sub restart_daemon {
    (my $plugin_folder = $lbpbindir) =~ s{.*/}{};
    my $daemon = "$lbhomedir/system/daemons/plugins/$plugin_folder";
    if (-x $daemon) {
        system("$daemon restart >>'$lbplogdir/daemon-restart.log' 2>&1");
    }
}

sub run_auth_helper {
    my (@args) = @_;
    my $script = "$lbpbindir/roborock-coupler.py";
    my $python = "$lbpdatadir/venv/bin/python";
    $python = "/usr/bin/python3" if !-x $python;
    local $ENV{LBHOMEDIR} = $lbhomedir;
    local $ENV{LBPBINDIR} = $lbpbindir;
    local $ENV{LBPCONFIGDIR} = $lbpconfigdir;
    local $ENV{LBPDATADIR} = $lbpdatadir;
    local $ENV{LBPLOGDIR} = $lbplogdir;
    open my $pipe, "-|", $python, $script, "auth", @args
        or return (0, "Could not start Roborock auth helper: $!", {});
    local $/;
    my $output = <$pipe>;
    close $pipe;
    my $data = eval { JSON::PP->new->decode($output || "{}") };
    $data = {} if ref($data) ne "HASH";
    my $ok = $data->{ok} ? 1 : 0;
    my $message = $data->{message} || ($ok ? "Roborock auth helper finished" : "Roborock auth helper failed");
    return ($ok, $message, $data);
}

sub has_verified_auth {
    my ($roborock) = @_;
    return 0 if ref($roborock) ne "HASH";
    my $auth = $roborock->{auth};
    return 0 if ref($auth) ne "HASH";
    my $user_data = $auth->{user_data};
    return ref($user_data) eq "HASH" && scalar(keys %{$user_data}) ? 1 : 0;
}

sub has_pending_auth {
    my ($roborock) = @_;
    return 0 if ref($roborock) ne "HASH";
    my $auth = $roborock->{auth};
    return 0 if ref($auth) ne "HASH";
    return ref($auth->{pending}) eq "HASH" ? 1 : 0;
}

sub format_epoch {
    my ($value) = @_;
    return "" if ref($value) || !$value || $value !~ /^\d+$/;
    my $text = CORE::localtime(int($value));
    return "$text";
}

sub template_text {
    my ($value) = @_;
    return "" if !defined $value || ref($value);
    return "$value";
}

sub generate_csrf_token {
    my $bytes = "";
    if (open my $fh, "<:raw", "/dev/urandom") {
        read($fh, $bytes, 32);
        close $fh;
    }
    if (length($bytes) < 32) {
        $bytes = join(":", time, $$, rand(), rand(), {});
    }
    return unpack("H*", $bytes);
}

sub secure_eq {
    my ($left, $right) = @_;
    $left = "" if !defined $left;
    $right = "" if !defined $right;
    return 0 if length($left) != length($right);
    my $diff = 0;
    for my $i (0 .. length($left) - 1) {
        $diff |= ord(substr($left, $i, 1)) ^ ord(substr($right, $i, 1));
    }
    return $diff == 0 ? 1 : 0;
}

sub ensure_csrf_token {
    my ($data) = @_;
    $data->{security} = {} if ref($data->{security}) ne "HASH";
    my $token = $data->{security}->{csrf_token} || "";
    if ($token !~ /^[a-f0-9]{64,}$/) {
        $token = generate_csrf_token();
        $data->{security}->{csrf_token} = $token;
        write_user_file($data);
    }
    return $token;
}

my $defaults = read_json_file($defaultsfile);
my $legacy_user = read_json_file($legacy_userfile);
my $user = merge_hash($legacy_user, read_json_file($userfile));
my $cfg = merge_hash($defaults, $user);
my $runtime_status = read_json_file($statusfile);
my $csrf_token = ensure_csrf_token($user);
my $is_state_post = $cgi->request_method eq "POST" && (
    defined $cgi->param("save")
    || defined $cgi->param("request_code")
    || defined $cgi->param("verify_code")
    || defined $cgi->param("refresh_devices")
);

if ($is_state_post && !secure_eq(rc_trim(scalar $cgi->param("csrf_token") || ""), $csrf_token)) {
    $errormsg = "Security token expired. Reload the page and try again.";
}

my $is_auth_action = $is_state_post && (
    defined $cgi->param("request_code")
    || defined $cgi->param("verify_code")
    || defined $cgi->param("refresh_devices")
);

if ($is_state_post && !$errormsg) {
    my $email = rc_trim(scalar $cgi->param("roborock_email") || "");
    my $region = rc_trim(scalar $cgi->param("roborock_region") || "auto");
    $region = "auto" if $region !~ /^(auto|US|EU|RU|CN)$/;
    my $old_email = $cfg->{roborock}->{email} || "";
    my $old_region = $cfg->{roborock}->{region} || "auto";

    if ($is_auth_action) {
        # Auth actions (Send Code / Verify / Refresh Devices): only persist
        # the email/region fields.  If the form submitted an empty email
        # (stale page load), fall back to the saved value so auth is not
        # accidentally wiped.
        $email = $old_email if $email eq "";
        $region = $old_region if $region eq "auto" && $old_region ne "auto";
        $user->{roborock}->{email} = $email;
        $user->{roborock}->{region} = $region;
        delete $user->{roborock}->{password};
        if ($email ne $old_email || $region ne $old_region) {
            delete $user->{roborock}->{auth};
        }
    } else {
        # Explicit Save: update all settings from the form.
        $user->{enabled} = $cgi->param("enabled") ? JSON::PP::true : JSON::PP::false;
        $user->{demo_mode} = $cgi->param("demo_mode") ? JSON::PP::true : JSON::PP::false;
        $user->{integration_mode} = rc_trim(scalar $cgi->param("integration_mode") || "standalone");
        $user->{integration_mode} = "standalone" if $user->{integration_mode} !~ /^(standalone|ha-assisted|adapter)$/;
        $user->{poll_interval_seconds} = clamp_int(scalar $cgi->param("poll_interval_seconds"), 30, 10, 3600);
        $user->{timeout_seconds} = clamp_int(scalar $cgi->param("timeout_seconds"), 15, 5, 120);

        my $command_mode = rc_trim(scalar $cgi->param("command_mode") || "safe");
        $command_mode = "safe" if $command_mode !~ /^(monitor-only|safe|full)$/;
        $user->{command_mode} = $command_mode;

        $user->{roborock}->{email} = $email;
        $user->{roborock}->{region} = $region;
        delete $user->{roborock}->{password};
        if ($email ne $old_email || $region ne $old_region) {
            delete $user->{roborock}->{auth};
        }

        $user->{mqtt}->{use_loxberry_broker} = $cgi->param("use_loxberry_mqtt") ? JSON::PP::true : JSON::PP::false;
        $user->{mqtt}->{register_mqtt_subscription} = $cgi->param("register_mqtt_subscription") ? JSON::PP::true : JSON::PP::false;
        $user->{mqtt}->{host} = rc_trim(scalar $cgi->param("mqtt_host") || "localhost");
        $user->{mqtt}->{port} = clamp_int(scalar $cgi->param("mqtt_port"), 1883, 1, 65535);
        $user->{mqtt}->{username} = rc_trim(scalar $cgi->param("mqtt_username") || "");
        my $mqtt_password = scalar $cgi->param("mqtt_password");
        if (defined $mqtt_password && rc_trim($mqtt_password) ne "") {
            $user->{mqtt}->{password} = rc_trim($mqtt_password);
        } elsif (!exists $user->{mqtt}->{password} && exists $cfg->{mqtt}->{password}) {
            $user->{mqtt}->{password} = $cfg->{mqtt}->{password};
        }
        $user->{mqtt}->{topic_prefix} = sanitize_topic_prefix(scalar $cgi->param("mqtt_topic_prefix") || "roborock-coupler");
        $user->{devices} = parse_device_table($cgi, $cfg);
    }

    $errormsg = write_user_file($user);
    if (!$errormsg) {
        $cfg = merge_hash($defaults, $user);
        if (defined $cgi->param("request_code")) {
            my ($ok, $message) = run_auth_helper("request-code");
            if ($ok) {
                $authmsg = $message;
                $code_requested = 1;
            } else {
                $errormsg = $message;
            }
            $user = merge_hash($legacy_user, read_json_file($userfile));
            $cfg = merge_hash($defaults, $user);
        } elsif (defined $cgi->param("verify_code")) {
            my $code = rc_trim(scalar $cgi->param("roborock_verify_code") || "");
            my ($ok, $message) = run_auth_helper("verify-code", $code);
            if ($ok) {
                $authmsg = $message;
                my ($discover_ok, $discover_message) = run_auth_helper("discover-devices");
                if ($discover_ok) {
                    $authmsg .= ". " . $discover_message;
                } else {
                    $authmsg .= ". Device discovery will retry after the daemon restarts.";
                    $errormsg = $discover_message if !$errormsg;
                }
                $saved = 1;
                restart_daemon();
            } else {
                $errormsg = $message;
            }
            $user = merge_hash($legacy_user, read_json_file($userfile));
            $cfg = merge_hash($defaults, $user);
        } elsif (defined $cgi->param("refresh_devices")) {
            my ($ok, $message) = run_auth_helper("discover-devices");
            if ($ok) {
                $authmsg = $message;
                $saved = 1;
                restart_daemon();
            } else {
                $errormsg = $message;
            }
            $user = merge_hash($legacy_user, read_json_file($userfile));
            $cfg = merge_hash($defaults, $user);
        } else {
            $saved = 1;
            restart_daemon();
        }
    }
}

my $pidfile = "$lbplogdir/roborock-coupler.pid";
my $daemon_state = "unknown";
my $daemon_running = 0;
if (-f $pidfile) {
    my $pid = do { local (@ARGV, $/) = $pidfile; <> };
    chomp $pid if defined $pid;
    if ($pid && kill(0, $pid)) {
        $daemon_state = "running (PID $pid)";
        $daemon_running = 1;
    } else {
        $daemon_state = "stopped (stale pidfile)";
    }
} elsif (!$cfg->{enabled}) {
    $daemon_state = "disabled";
} elsif ($cfg->{demo_mode}) {
    $daemon_state = "stopped";
} elsif (!$cfg->{roborock}->{email} || !has_verified_auth($cfg->{roborock})) {
    $daemon_state = "not configured (verify Roborock email)";
} else {
    $daemon_state = "stopped";
}

my $logfile = "$lbplogdir/roborock-coupler.log";
my $log_size = -f $logfile ? (-s $logfile) : 0;

my $lb_mqtt_host = "";
my $lb_mqtt_port = "";
my $lb_mqtt_user = "";
my $lb_mqtt_available = 0;
eval {
    require LoxBerry::IO;
    my $cred = LoxBerry::IO::mqtt_connectiondetails();
    if ($cred && $cred->{brokerhost}) {
        $lb_mqtt_host = $cred->{brokerhost};
        $lb_mqtt_port = $cred->{brokerport};
        $lb_mqtt_user = $cred->{brokeruser} || "";
        $lb_mqtt_available = 1;
    }
};

my $command_mode = $cfg->{command_mode} || "safe";
my $integration_mode = $cfg->{integration_mode} || "standalone";
my $roborock_auth = ref($cfg->{roborock}->{auth}) eq "HASH" ? $cfg->{roborock}->{auth} : {};
my $auth_pending = has_pending_auth($cfg->{roborock});
my $auth_verified = has_verified_auth($cfg->{roborock});
my $auth_pending_at = "";
if ($auth_pending && ref($roborock_auth->{pending}) eq "HASH") {
    $auth_pending_at = format_epoch($roborock_auth->{pending}->{requested_at});
}
my $device_rows = device_rows($cfg);

print $cgi->header(-type => "text/html", -charset => "utf-8");

my $template = HTML::Template->new(
    filename => "$lbptemplatedir/settings.html",
    die_on_bad_params => 0,
    loop_context_vars => 1,
    global_vars => 1,
);

$template->param(
    TITLE => "Roborock Coupler",
    VERSION => $version,
    SAVED => $saved,
    CODE_REQUESTED => $code_requested,
    AUTH_MESSAGE => $authmsg,
    ERROR => $errormsg,
    SELF_URL => $ENV{REQUEST_URI} || "",
    CSRF_TOKEN => $csrf_token,
    DAEMON_STATE => $daemon_state,
    DAEMON_RUNNING => $daemon_running,
    LOG_PATH => $logfile,
    LOG_SIZE => $log_size,
    LAST_STATUS => $runtime_status->{status} || "",
    LAST_ERROR => $runtime_status->{message} || "",
    LAST_STATUS_AT => $runtime_status->{updated_at} || "",
    ENABLED => $cfg->{enabled} ? 1 : 0,
    DEMO_MODE => $cfg->{demo_mode} ? 1 : 0,
    INTEGRATION_STANDALONE => $integration_mode eq "standalone" ? 1 : 0,
    INTEGRATION_HA => $integration_mode eq "ha-assisted" ? 1 : 0,
    INTEGRATION_ADAPTER => $integration_mode eq "adapter" ? 1 : 0,
    ROBOROCK_EMAIL => $cfg->{roborock}->{email} || "",
    ROBOROCK_AUTH_VERIFIED => $auth_verified,
    ROBOROCK_AUTH_PENDING => $auth_pending,
    ROBOROCK_AUTH_AT => template_text(format_epoch($roborock_auth->{authenticated_at})),
    ROBOROCK_AUTH_PENDING_AT => template_text($auth_pending_at),
    ROBOROCK_BASE_URL => template_text($roborock_auth->{base_url}),
    REGION_AUTO => ($cfg->{roborock}->{region} || "auto") eq "auto" ? 1 : 0,
    REGION_US => ($cfg->{roborock}->{region} || "") eq "US" ? 1 : 0,
    REGION_EU => ($cfg->{roborock}->{region} || "") eq "EU" ? 1 : 0,
    REGION_RU => ($cfg->{roborock}->{region} || "") eq "RU" ? 1 : 0,
    REGION_CN => ($cfg->{roborock}->{region} || "") eq "CN" ? 1 : 0,
    COMMAND_MONITOR => $command_mode eq "monitor-only" ? 1 : 0,
    COMMAND_SAFE => $command_mode eq "safe" ? 1 : 0,
    COMMAND_FULL => $command_mode eq "full" ? 1 : 0,
    POLL_INTERVAL_SECONDS => $cfg->{poll_interval_seconds} || 30,
    TIMEOUT_SECONDS => $cfg->{timeout_seconds} || 15,
    USE_LOXBERRY_MQTT => (exists $cfg->{mqtt}->{use_loxberry_broker} ? ($cfg->{mqtt}->{use_loxberry_broker} ? 1 : 0) : 1),
    LB_MQTT_AVAILABLE => $lb_mqtt_available,
    LB_MQTT_HOST => $lb_mqtt_host,
    LB_MQTT_PORT => $lb_mqtt_port,
    LB_MQTT_USER => $lb_mqtt_user,
    MQTT_HOST => $cfg->{mqtt}->{host} || "localhost",
    MQTT_PORT => $cfg->{mqtt}->{port} || 1883,
    MQTT_USERNAME => $cfg->{mqtt}->{username} || "",
    MQTT_PASSWORD_SET => ($cfg->{mqtt}->{password} && length $cfg->{mqtt}->{password}) ? 1 : 0,
    MQTT_TOPIC_PREFIX => $cfg->{mqtt}->{topic_prefix} || "roborock-coupler",
    REGISTER_MQTT_SUB => (exists $cfg->{mqtt}->{register_mqtt_subscription} ? ($cfg->{mqtt}->{register_mqtt_subscription} ? 1 : 0) : 1),
    DEVICES => $device_rows,
    HAS_DEVICES => scalar(@{$device_rows}) ? 1 : 0,
    DEVICE_COUNT => scalar(@{$device_rows}),
);

LoxBerry::Web::lbheader("Roborock Coupler", "https://github.com/jochi/loxberry-plugin-roborock-coupler", "");
print $template->output;
LoxBerry::Web::lbfooter();

exit 0;
