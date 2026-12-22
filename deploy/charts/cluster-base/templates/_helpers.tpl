{{- define "cluster-base.namespaces" -}}
{{- $all := list -}}
{{- range .Values.namespaces }}{{ $all = append $all . }}{{ end -}}
{{- range .Values.tenants }}{{ $all = append $all (printf "sandboxes-%s" .) }}{{ end -}}
{{- toJson $all -}}
{{- end -}}
