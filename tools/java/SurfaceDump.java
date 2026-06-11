import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Dumps the observable public surface of a generated device library: every
 * public class reachable from the device root, with its public fields,
 * methods and static-final constant values. Output is sorted text, one entry
 * per line, so two builds can be compared with string equality.
 *
 * Usage: java SurfaceDump <root-class-fqn>
 */
public final class SurfaceDump {
    public static void main(String[] args) throws Exception {
        Class<?> root = Class.forName(args[0]);
        String pkg = root.getPackageName();
        Set<Class<?>> visited = new HashSet<>();
        Deque<Class<?>> queue = new ArrayDeque<>();
        List<String> lines = new ArrayList<>();
        queue.add(root);
        while (!queue.isEmpty()) {
            Class<?> cls = queue.poll();
            if (!visited.add(cls)) {
                continue;
            }
            String cn = name(cls, pkg);
            lines.add("CLASS " + cn);
            for (Field f : cls.getDeclaredFields()) {
                if (!Modifier.isPublic(f.getModifiers()) || f.isSynthetic()) {
                    continue;
                }
                if (Modifier.isStatic(f.getModifiers())
                        && Modifier.isFinal(f.getModifiers())
                        && (f.getType().isPrimitive())) {
                    lines.add("CONST " + cn + "." + f.getName() + " : "
                        + f.getType().getSimpleName() + " = " + f.get(null));
                } else {
                    lines.add("FIELD " + cn + "." + f.getName() + " : "
                        + name(f.getType(), pkg));
                }
                enqueue(f.getType(), pkg, queue);
            }
            for (Method m : cls.getDeclaredMethods()) {
                if (!Modifier.isPublic(m.getModifiers()) || m.isSynthetic()) {
                    continue;
                }
                StringBuilder sig = new StringBuilder();
                for (Class<?> p : m.getParameterTypes()) {
                    if (sig.length() > 0) {
                        sig.append(",");
                    }
                    sig.append(name(p, pkg));
                    enqueue(p, pkg, queue);
                }
                lines.add("METHOD " + cn + "." + m.getName() + "(" + sig
                    + ") -> " + name(m.getReturnType(), pkg));
                enqueue(m.getReturnType(), pkg, queue);
            }
            for (Class<?> inner : cls.getDeclaredClasses()) {
                if (Modifier.isPublic(inner.getModifiers())) {
                    enqueue(inner, pkg, queue);
                }
            }
        }
        lines.sort(null);
        for (String line : lines) {
            System.out.println(line);
        }
    }

    private static void enqueue(Class<?> t, String pkg, Deque<Class<?>> q) {
        if (t.isArray()) {
            t = t.componentType();
        }
        if (!t.isPrimitive() && t.getPackageName().equals(pkg)) {
            q.add(t);
        }
    }

    private static String name(Class<?> t, String pkg) {
        String n = t.getName().replace('$', '.');
        if (n.startsWith(pkg + ".")) {
            n = n.substring(pkg.length() + 1);
        }
        return n;
    }
}
