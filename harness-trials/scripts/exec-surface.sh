#!/usr/bin/env bash
# Compute executable shell text without running the command.
_EXEC_SURFACE_LEX='
my $s = do { local $/; <STDIN> }; $s = "" unless defined $s;
my ($i, $n, $SQ) = (0, length $s, "\x27");
sub top {
  my ($end) = @_; my ($o, $depth) = ("", 0);
  while ($i < $n) {
    my $c = substr($s, $i, 1);
    if ($c eq "\\") { $o .= substr($s, $i, 2); $i += 2; next; }
    if (defined $end && $end eq "`" && $c eq "`") { $i++; return $o; }
    if (defined $end && $end eq ")") {
      if ($c eq "(") { $depth++; }
      elsif ($c eq ")") { if ($depth == 0) { $i++; return $o; } $depth--; }
    }
    if ($c eq $SQ) {
      my $j = index($s, $SQ, $i + 1);
      if ($j < 0) { $o .= substr($s, $i); $i = $n; last; }
      $o .= " $SQ$SQ "; $i = $j + 1; next;
    }
    if ($c eq "\"") { $i++; $o .= dq(); next; }
    if ($c eq "#" && ($i == 0 || substr($s, $i - 1, 1) =~ /[\s;&|()]/)) {
      my $j = index($s, "\n", $i); $i = $j < 0 ? $n : $j; next;
    }
    if ($c eq "\$" && substr($s, $i + 1, 1) eq "(") { $i += 2; $o .= "\$(" . top(")") . ")"; next; }
    if ($c eq "`") { $i++; $o .= "`" . top("`") . "`"; next; }
    $o .= $c; $i++;
  }
  return $o;
}
sub dq {
  my ($b, $dyn, $sp, @live) = ("", 0, 0);
  while ($i < $n) {
    my $c = substr($s, $i, 1);
    if ($c eq "\\") { $b .= substr($s, $i, 2); $i += 2; next; }
    if ($c eq "\"") { $i++; return !$dyn ? " \"\" " : !$sp ? "\"$b\"" : "\"" . join(" ", @live) . "\""; }
    if ($c eq "\$" && substr($s, $i + 1, 1) eq "(") { $dyn = 1; $i += 2; my $t = "\$(" . top(")") . ")"; $b .= $t; push @live, $t; next; }
    if ($c eq "`") { $dyn = 1; $i++; my $t = "`" . top("`") . "`"; $b .= $t; push @live, $t; next; }
    if ($c eq "\$") {
      pos($s) = $i;
      if ($s =~ /\G(\$(?:\{[^}"]*\}|[A-Za-z_][A-Za-z0-9_]*|[0-9#?\$!@*-]))/gc) {
        $dyn = 1; $b .= $1; push @live, $1; $i += length $1; next;
      }
    }
    $dyn = 1 if $c eq "\$";
    $sp = 1 if $c =~ /\s/;
    $b .= $c; $i++;
  }
  return "\"$b\"";
}
print top(undef);
'

exec_surface() {
  local out
  out=$(printf '%s' "$1" \
        | perl -0777 -pe 's/<<-?[ \t]*[\x27"]?(\w+)[\x27"]?([^\n]*)\n.*?^\t*\1[ \t]*$/ <<HEREDOC $2 /gms' \
        | perl -e "$_EXEC_SURFACE_LEX") || out="$1"
  printf '%s' "$out"
}

is_reentry() {
  grep -qE '(^|[;&|]|&&)[[:space:]]*(eval\b|ssh[[:space:]])|\|[[:space:]]*(bash|sh|zsh|dash)\b|(^|[^[:alnum:]_./-])(bash|sh|zsh|dash)[[:space:]]+(-[a-z]*c\b|<<)|(^|[^[:alnum:]_./-])adb([[:space:]]+[^[:space:];&|]+)*[[:space:]]+shell([[:space:]]|$)' <<<"$1"
}
command=$(cat)
surface=$(exec_surface "$command")
if is_reentry "$surface"; then
  printf '%s' "$command"
else
  printf '%s' "$surface"
fi
